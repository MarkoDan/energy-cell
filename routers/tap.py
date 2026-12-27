from fastapi import APIRouter, HTTPException
from database import get_db
from routers.users import _find_apartment_id
from pydantic import BaseModel
from security import verify_pin, check_pin
from datetime import datetime
from emailer import send_log


router = APIRouter(prefix="/tap")

PULSES_PER_LITER = 5800

class TapStart(BaseModel):
    node_key: str
    apartment_code: str
    pin: str
    liters: float

class Pulse(BaseModel):
    node_key: str
    pulses: int

class Finish(BaseModel):
    node_key: str
    final_pulses: int
    reason: str

class Abort(BaseModel):
    node_key: str

class PinCheck(BaseModel):
    node_key: str
    apartment_code: str
    pin: str


@router.post("/start")
def tap_start(body: TapStart):

    con = get_db()
    with con.cursor() as cur:
        # 1. Node
        cur.execute("SELECT id FROM nodes WHERE node_key = %s",
            (body.node_key,),            
        )
        node = cur.fetchone()
        if node is None:
            con.close()
            raise HTTPException(404, "Unknown node")

        # 2. Apartment
        apartment_id = _find_apartment_id(cur, body.apartment_code)
        if apartment_id is None:
            con.close()
            raise HTTPException(404, "Uknown apartment code")

        # 3. Who is this? Find the user based on the apartment id
        cur.execute("SELECT id, pin_hash, pin_salt FROM users WHERE apartment_id = %s",
                    (apartment_id,),
        )

        user_id = None
        for c in cur.fetchall():
            if check_pin(body.pin, c["pin_hash"], c["pin_salt"]):
                user_id = c["id"]
                break
        if user_id is None:
            con.close()
            raise HTTPException(403, "Wrong PIN")

        # 4. Are they ALLOWED?
        con.close()

        allowed, reason = verify_pin(user_id, body.pin)

        if not allowed:
            raise HTTPException(403, f"Not allowed: {reason}")

        # 5. Balance
        con = get_db()
        with con.cursor() as cur:
            cur.execute("SELECT balance_liters FROM accounts WHERE apartment_id = %s",
                        (apartment_id,),
            )
            row = cur.fetchone()

            if row is None or row["balance_liters"] < body.liters:
                con.close()
                raise HTTPException(409, "Insufficient balance")


        # 5b. Node capacity

            cur.execute("SELECT cfg_value FROM config WHERE cfg_key = 'MAX_CONCURRENT_PER_NODE'")
            row = cur.fetchone()
            if row:
                max_concurrent = int(row["cfg_value"])
            else:
                max_concurrent = 1

            cur.execute("SELECT COUNT(*) AS c FROM tap_sessions "
                        "WHERE node_id = %s AND status = 'ACTIVE'", (node["id"],))

            if cur.fetchone()["c"] >= max_concurrent:
                con.close()
                raise HTTPException(409, "Node busy - try again shortly")
        
        # 5c. Apartment already dispencing? (keypad double-press)
            cur.execute("SELECT COUNT(*) AS c FROM tap_sessions "
                        "WHERE apartment_id = %s AND status = 'ACTIVE'", (apartment_id,))

            if cur.fetchone()["c"] >= 1:
                con.close()
                raise HTTPException(409, "Session already active for this apartment")
            
        # 6. Create session
            cur.execute(
                "INSERT INTO tap_sessions (node_id, user_id, apartment_id, requested_liters, status, started_at)"
                "VALUES (%s, %s, %s, %s, 'ACTIVE', NOW())",
                (node["id"], user_id, apartment_id, body.liters) 
            )
            session_id = cur.lastrowid
        con.close()

    return {"session_id": session_id, "authorized": True, "requested_liters": body.liters}
    
    
@router.post("/{session_id}/pulses")
def register_pulses(session_id: int, body: Pulse):
    con = get_db()

    with con.cursor() as cur:
        # 1. Which node is calling
        cur.execute("SELECT id FROM nodes WHERE node_key = %s", (body.node_key,),)
        node = cur.fetchone()
        if node is None:
            con.close()
            raise HTTPException(404, "Unknown node")

        # 2. Load THE session from the URL id
        cur.execute("SELECT node_id, requested_liters, delivered_liters, status FROM tap_sessions WHERE id=%s", (session_id,),)
        s = cur.fetchone()

        if s is None:
            con.close()
            raise HTTPException(404, "Session not found")

        if s["node_id"] != node["id"]:
            con.close()
            raise HTTPException(403, "Session does not belong to this node")

        if s["status"] != "ACTIVE":
            con.close()
            raise HTTPException(409, f"Session is {s['status']}")

        # 3. Convert and update
        delivered = body.pulses / _pulses_per_liter(cur)

        cur.execute("UPDATE tap_sessions SET delivered_liters= %s, last_pulse_at = NOW() WHERE id=%s",
                    (delivered, session_id)
        )

        keep_flowing = delivered < s["requested_liters"]

    con.close()

    return {"delivered_liters": delivered, "keep_flowing": keep_flowing}


# Helper functions

def close_session(cur, session_id: int, final_liters: float, reason: str) -> dict:

    cur.execute(
        "SELECT ts.status, ts.apartment_id, ts.user_id, ts.requested_liters, "
        "a.code AS apartment_code, n.location AS node_name "
        "FROM tap_sessions ts "
        "JOIN apartments a ON a.id = ts.apartment_id "
        "JOIN nodes n ON n.id = ts.node_id "
        "WHERE ts.id = %s",
        (session_id,),
    )
    s = cur.fetchone()
    if s is None:
        raise HTTPException(404, "Session not found")
    
    if s["status"] != "ACTIVE":
        #already closed -> report, don't touch the money
        return {"status": s["status"].lower(), "deliver_liters": final_liters, "debited": 0}

    # Decide final status
    if reason == "delivered":
        status = "DONE"
    elif reason == "stopped":
        status = "ABORTED"
    else:
        status = "ERROR_LOCKED"

    # 3. Close the session row
    cur.execute(
        "UPDATE tap_sessions SET status = %s, delivered_liters= %s, ended_at = NOW() "
        "WHERE id = %s", (status, final_liters, session_id),
    )

    # 4. Debit the account, charge the delivered liters
    cur.execute(
        "UPDATE accounts SET balance_liters = balance_liters - %s "
        "WHERE apartment_id = %s", (final_liters, s["apartment_id"]),
    )

    # 5. Write the logbook row with the new balance
    cur.execute(
        "SELECT balance_liters FROM accounts WHERE apartment_id = %s",
        (s["apartment_id"],),
    )
    _tank_take(cur, final_liters)
    new_balance = cur.fetchone()["balance_liters"]
    cur.execute(
        "INSERT INTO transactions (apartment_id, user_id, tap_session_id, type, "
        "amount_liters, balance_after, note) "
        "VALUES (%s, %s, %s, 'TAP', %s, %s, %s)",
        (s["apartment_id"], s["user_id"], session_id,
        -final_liters, new_balance, f"Tap session {session_id} ({status})"),
    )

    #Email logs integration
    liters = final_liters
    status_dk = "Afbrudt" if reason == "stopped" else "Afsluttet"
    subject = f"Diesel on Demand - tankning {status_dk} ({final_liters:.1f} L)"
    body = (
        f"Node: {s['node_name']}\n"
        f"Lejlighed: {s['apartment_code']}\n"
        f"Status: {status}\n"
        f"Mængde: {liters:.1f} L\n"
        f"Debet: {final_liters:.2f} kr\n"
        f"Ny saldo: {new_balance:.2f} kr\n"
        f"Årsag: {reason}\n"
    )
    try:
        send_log(subject, body)
    except Exception:
        pass

    return {"status": status.lower(), "delivered_liters": final_liters, "debited": final_liters}


def _pulses_per_liter(cur) -> float:
    cur.execute("SELECT cfg_value FROM config WHERE cfg_key = 'PULSES_PER_LITER'")
    row = cur.fetchone()
    return float(row["cfg_value"]) if row else 5800.0


@router.post("/{session_id}/finish")
def finish(session_id: int, body: Finish):

    con = get_db()
    with con.cursor() as cur:
        cur.execute("SELECT id from nodes WHERE node_key=%s",
                    (body.node_key,),
        )
        node = cur.fetchone()
        if node is None:
            con.close()
            raise HTTPException(404, "Unknown node")
        
        cur.execute("SELECT node_id, requested_liters, delivered_liters, status FROM tap_sessions WHERE id=%s", (session_id,),)
        s = cur.fetchone()
        if s is None:
            con.close()
            raise HTTPException(404, "Session not found")

        if s["node_id"] != node["id"]:
            con.close()
            raise HTTPException(403, "Session does not belong to this node")
        
        if s["status"] != "ACTIVE":
            con.close()
            raise HTTPException(409, f"Session is {s['status']}")

        final_liters = body.final_pulses / _pulses_per_liter(cur)
        result = close_session(cur, session_id, final_liters, body.reason)
        
    con.close()
    return result

@router.post("/{session_id}/abort")
def abort(session_id: int, body: Abort):

    con = get_db()

    with con.cursor() as cur:
        cur.execute("SELECT id FROM nodes WHERE node_key = %s",
                    (body.node_key,),
        )
        node = cur.fetchone()
        if node is None:
            con.close()
            raise HTTPException(404, "Node not found")

        cur.execute("SELECT node_id, delivered_liters, status FROM tap_sessions WHERE id=%s", 
                    (session_id,),
        )
        s = cur.fetchone()
        if s is None:
            con.close()
            raise HTTPException(404, "Session not found")
        
        if s["node_id"] != node["id"]:
            con.close()
            raise HTTPException(403, "Session does not belong to this node")

        if s["status"] != "ACTIVE":
            con.close()
            raise HTTPException(409, f"Session is {s['status']}")
        
        result = close_session(cur, session_id, s["delivered_liters"], "stopped")
    
        con.close()
        return result


@router.post("/verify-pin")
def verify_pin_route(body: PinCheck):
    con = get_db()

    try:
        with con.cursor() as cur:
            #node must be known
            cur.execute("SELECT id FROM nodes WHERE node_key = %s",
                        (body.node_key,))

            if cur.fetchone() is None:
                raise HTTPException(404, "Unknown node")

            apartment_id = _find_apartment_id(cur, body.apartment_code)
            if apartment_id is None:
                raise HTTPException(404, "Unknown apartment code")

            # find user whose PIN matches (same pattern as tap_start)
            cur.execute("SELECT id, pin_hash, pin_salt FROM users "
                        "WHERE apartment_id = %s", (apartment_id,))

            user_id = None
            for c in cur.fetchall():
                if check_pin(body.pin, c["pin_hash"], c["pin_salt"]):
                    user_id = c["id"]
                    if not c["pin_hash"].startswith("$2"):

                        new_hash, new_salt = verify_pin(body.pin)
                        cur.execute("UPDATE users SET pin_hash = %s, pin_salt = %s WHERE id = %s",
                        (new_hash, new_salt, user_id))

                        con.commit()
                    break

            if user_id is None:
                raise HTTPException(403, "Wrong PIN")
        
    finally:
        con.close()

    allowed, reason = verify_pin(user_id, body.pin)
    if not allowed:
        raise HTTPException(403, f"Not allowed: {reason}")

    return {"valid": True}



def _tank_take(cur, liters: float):
    cur.execute("SELECT cfg_value FROM config WHERE cfg_key = % 'TANK_LEVEL_LITERS'")
    row = cur.fetchone()

    if row:
        level = float(row["cfg_value"])
    else:
        level = 1000

    new_level = max(0.0, level - liters)

    cur.execute("INSERT INTO config (cfg_key, cfg_value) VALUES ('TANK_LEVEL_LITERS', %s) " \
    "ON DUPLICATE KEY UPDATE cfg_value = VALUES(cfg_value)",
    (f"{new_level:.2f}",))
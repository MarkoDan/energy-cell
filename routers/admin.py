import os
from fastapi import APIRouter, Depends, HTTPException, Header
from database import get_db
from datetime import datetime, timedelta
from pydantic import BaseModel
from enum import Enum
import secrets
import pymysql
from security import _update_attempts, check_pin, get_current_user, check_lockout, record_failed_attempt, clear_attempts
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from fastapi import Request


router = APIRouter(prefix="/admin", tags=["admin"])
limiter = Limiter(key_func=get_remote_address)

ADMIN_KEY = os.environ["ADMIN_API_KEY"]

class AdminLogin(BaseModel):
    email: str
    password: str

class ConfigItem(BaseModel):
    cfg_key: str
    cfg_value: str

class NodeType(Enum):
    floor_tap = "floor_tap"
    stander = "stranded"
    
class RegisterNode(BaseModel):
    location: str
    node_type: NodeType

class TankRefill(BaseModel):
    liters: int

def require_admin(request: Request, user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(403, "Admin required")
    return user


@router.post("/login")
@limiter.limit("10/minute")
def admin_login(request: Request, body: AdminLogin):
    con = get_db()

    try:
        
        with con.cursor() as cur:
            cur.execute("SELECT id, password_hash, role FROM users WHERE email = %s", (body.email,))
            user = cur.fetchone()

            if user:
                locked_ok, _ = check_lockout(user["id"])
                if not locked_ok:
                    raise HTTPException(403, "Kontoen er midlertidigt låst")

            if (not user or user["role"] != "admin" or not user["password_hash"]
            or not check_pin(body.password, user["password_hash"], "")):
                if user:
                    record_failed_attempt(user["id"])
                raise HTTPException(401, "Forkert email eller adgangskode")

            clear_attempts(user["id"])
            
            token = secrets.token_hex(32)

            cur.execute("DELETE FROM sessions WHERE user_id = %s AND expires_at < NOW()", (user["id"],))
            cur.execute("INSERT INTO sessions (token, user_id, expires_at) "
            "VALUES (%s, %s, DATE_ADD(NOW(), INTERVAL 30 DAY))",
            (token, user["id"]))

        con.commit()
    finally:
        con.close()

    return {"token": token}



@router.get("/config")
def get_config(_: None = Depends(require_admin)):

    con = get_db()
    with con.cursor() as cur:
        cur.execute("SELECT cfg_key, cfg_value FROM config")
        rows = cur.fetchall()

    con.close()
    return {row["cfg_key"]: row["cfg_value"] for row in rows}


@router.get("/overview")
def get_overview(_: None = Depends(require_admin)):

    con = get_db()
    try:
        with con.cursor() as cur:
            cur.execute("SELECT delivered_liters FROM tap_sessions")
            rows = cur.fetchall()
            total = sum(float(row["delivered_liters"] or 0) for row in rows)

            cutoff = datetime.now() - timedelta(minutes=5)
            cur.execute("SELECT COUNT(*) AS c FROM nodes WHERE last_seen >= %s",
                        (cutoff,))
            active_nodes = cur.fetchone()["c"]

            cur.execute("SELECT id, apartment_id, node_id, delivered_liters, started_at "
                        "FROM tap_sessions WHERE status = 'ACTIVE'")
            active_sessions = cur.fetchall()

            cur.execute("SELECT COUNT(*) AS c FROM tap_sessions WHERE status = 'ABORTED'")
            aborted = cur.fetchone()["c"]

            cur.execute("SELECT COALESCE(SUM(delivered_liters), 0) AS t "
                        "FROM tap_sessions WHERE created_at >= CURDATE()")
            today_liters = float(cur.fetchone()["t"])

            cur.execute("SELECT COALESCE(SUM(amount_dkk), 0) AS r FROM deposit_events")
            revenue_dkk = float(cur.fetchone()["r"])

            cur.execute("SELECT cfg_key, cfg_value FROM config "
                        "WHERE cfg_key IN ('TANK_LEVEL_LITERS', 'TANK_CAPACITY_LITERS')")
            cfg = {r["cfg_key"]: float(r["cfg_value"]) for r in cur.fetchall()}

    finally:
        con.close()

    return {
        "total_delivered_liters": total,
        "today_liters": today_liters,
        "revenue_dkk": revenue_dkk,
        "active_nodes": active_nodes,
        "active_sessions": active_sessions,
        "aborted_sessions": aborted,
        "tank": {
            "level_liters": cfg.get("TANK_LEVEL_LITERS", 1000.0),
            "capacity_liters": cfg.get("TANK_CAPACITY_LITERS", 1000.0),
        },
    }



@router.post("/config")
def config(item: ConfigItem, _: None = Depends(require_admin)):
    con = get_db()

    try:
        with con.cursor() as cur:
            cur.execute(
                "INSERT INTO config (cfg_key, cfg_value) VALUES (%s, %s) "
                "ON DUPLICATE KEY UPDATE cfg_value = VALUES(cfg_value)",
                (item.cfg_key, item.cfg_value),
            )
        con.commit()

    finally:
        con.close()

    return {"status": "saved", item.cfg_key: item.cfg_value}


@router.post("/nodes/register")
def register_node(node: RegisterNode, _: None = Depends(require_admin)):
    node_key = secrets.token_hex(16)
    con = get_db()

    try:
        with con.cursor() as cur:
            cur.execute("INSERT INTO nodes (node_key, location, node_type, last_seen) " \
            "VALUES(%s, %s, %s, NOW())",
            (node_key, node.location, node.node_type,))

        con.commit()
    except pymysql.err.IntegrityError:
        con.close()
        raise HTTPException(409, "Node key already exists")

    finally:
        con.close()

    return {"status": "registered", "node_key": node_key}


@router.get("/nodes")
def get_nodes(_: None = Depends(require_admin)):

    con = get_db()

    try:
        with con.cursor() as cur:
            cur.execute("SELECT id, node_key, location, node_type, last_seen "
                        "FROM nodes ORDER BY id")
            rows = cur.fetchall()

    finally:
        con.close()
    return rows


@router.get("/nodes/{node_id}")
def get_node_by_id(node_id: int, _: None = Depends(require_admin)):

    con = get_db()

    try:
        with con.cursor() as cur:
            cur.execute("SELECT id, node_key, location, node_type, last_seen " \
            "FROM nodes WHERE node_id = %s", (node_id,))
            row = cur.fetchone()

    finally:
        con.close()
    if row is None:
        raise HTTPException(404, "Node not found")

    return row


@router.post("/sessions/{session_id}/force-close")
def force_close_session(session_id: int, _: None = Depends(require_admin)):
    con = get_db()
    try:
        with con.cursor() as cur:
            # only ACTIVE sessions can be force-closed;
            # completed/aborted ones are history — hands off
            cur.execute("UPDATE tap_sessions SET status = 'CLOSED_BY_ADMIN', "
                        "ended_at = NOW() "
                        "WHERE id = %s AND status = 'ACTIVE'",
                        (session_id,))
            if cur.rowcount == 0:
                # distinguish "no such session" from "already finished"
                cur.execute("SELECT id FROM tap_sessions WHERE id = %s",
                            (session_id,))
                if cur.fetchone() is None:
                    raise HTTPException(404, "Session not found")
                con.close()
                raise HTTPException(409, "Session is not active")
        con.commit()
    finally:
        con.close()
    return {"status": "closed", "session_id": session_id}


@router.post("/tank/refill")
def refill_tank(body: TankRefill, _: None = Depends(require_admin)):

    if (body.liters < 0):
        raise HTTPException(400, "Liters must be a positive number")

    con = get_db()

    try:
        with con.cursor() as cur:
            cur.execute(
                "SELECT cfg_key, cfg_value FROM config " \
                "WHERE cfg_key IN ('TANK_LEVEL_LITERS', 'TANK_CAPACITY_LITERS')")

            for r in cur.fetchall():
                cfg = {r["cfg_key"]: float(r["cfg_value"])}

            capacity = cfg.get("TANK_CAPACITY_LITERS", 1000.0)
            level = cfg.get("TANK_LEVEL_LITERS", 1000.0)

            new_level = min(level + body.liters, capacity)

            cur.execute("INSERT INTO config (cfg_key, cfg_value) "
                        "VALUES ('TANK_LEVEL_LITERS', %s) "
                        "ON DUPLICATE KEY UPDATE cfg_value = VALUES(cfg_value)",
                        (f"{new_level:.2f}",))           
        
        con.commit()

    finally:
        con.close()

    return {"tank_level_liters": new_level, "tank_capacity": capacity}



@router.get("/sessions")
def get_sessions(status: str = "ACTIVE", _: None = Depends(require_admin)):

    con = get_db()

    try:
        with con.cursor() as cur:
            cur.execute(
                "SELECT s.id, ap.code AS apartment_code, s.requested_liters, "
                        "s.delivered_liters, s.started_at "
                        "FROM tap_sessions s "
                        "JOIN apartments ap ON ap.id = s.apartment_id "
                        "WHERE s.status = %s "
                        "ORDER BY s.started_at DESC LIMIT 20", (status,))

            rows = cur.fetchall()
    finally:
        con.close()

    return {"sessions": rows}


@router.post("/users/{user_id}/unlock")
def unlock_user(user_id: int, _=Depends(require_admin)):
    _update_attempts(user_id, 0, None)
    return {"status": "ok"}

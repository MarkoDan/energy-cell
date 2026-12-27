from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, EmailStr
from database import get_db
from security import hash_pin, verify_pin, check_pin, get_current_user, check_lockout, clear_attempts, record_failed_attempt
from fastapi import Request
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
import secrets
from fastapi import Depends
from typing import Optional


router = APIRouter(prefix="/users", tags=["users"])

limiter = Limiter(key_func=get_remote_address)


# ---- Schemas ----

class UserRegister(BaseModel):
    full_name: str
    email: EmailStr
    pin: str
    apartment_code: str

class Login(BaseModel):
    apartment_code: str
    pin: Optional[str] = None
    password: Optional[str] = None

class ChangePassword(BaseModel):
    current_password: str
    new_password: str

class UserOut(BaseModel):
    id: int
    full_name: str
    email: str
    apartment_code: str

class ChangePin(BaseModel):
    new_pin: str

class Summary(BaseModel):
    apartment_code: str
    pin: str


class CompleteProfile(BaseModel):
    apartment_code: str
    temp_pin: str
    full_name: str
    email: str
    new_pin: str
    password: str

# ---- Helper methods ----

def _find_apartment_id(cur, code: str):
    cur.execute("SELECT id FROM apartments WHERE code = %s", (code,))
    row = cur.fetchone()
    return row["id"] if row else None



# ---- Endpoints ----

@router.post("/register", response_model=UserOut)
def register_user(u: UserRegister):
    if len(u.pin) != 4 or not u.pin.isdigit():
        raise HTTPException(400, "PIN must be exactly 4 digits")

    pin_hash, pin_salt = hash_pin(u.pin)

    con = get_db()
    with con.cursor() as cur:
        apartment_id = _find_apartment_id(cur, u.apartment_code)
        if apartment_id is None:
            con.close()
            raise HTTPException(400, f"Apartment code '{u.apartment_code}' not found")
        try:
            cur.execute(
                "INSERT INTO users (apartment_id, full_name, email, pin_hash, pin_salt) "
                "VALUES (%s, %s, %s, %s, %s)",
                (apartment_id, u.full_name, u.email, pin_hash, pin_salt),
            )
        except Exception as e:
            con.close()
            if "Duplicate entry" in str(e):
                raise HTTPException(409, "Email already registered")
            raise

        user_id = cur.lastrowid
        cur.execute("INSERT IGNORE INTO accounts (apartment_id, balance_liters) VALUES (%s, 0.00)",
            (apartment_id,),
        )

        con.close()
        return UserOut(id=user_id, full_name=u.full_name, email=u.email, apartment_code=u.apartment_code)


@router.get("/summary")
@limiter.limit("10/minute")
def get_summary(request: Request, user=Depends(get_current_user)):
    user_id = user["id"]
    apartment_id = user["apartment_id"]

    con = get_db()
    try:
        with con.cursor() as cur:
            cur.execute("SELECT balance_liters FROM accounts WHERE apartment_id = %s",
                        (apartment_id,))
            row = cur.fetchone()

            if row is None:
                raise HTTPException(404, "Account not found")
            balance_liters = float(row["balance_liters"])

            cur.execute("SELECT created_at, type, amount_liters, balance_after, note "
                        "FROM transactions WHERE apartment_id = %s "
                        "ORDER BY created_at DESC LIMIT 10",
                        (apartment_id,))
            tx = cur.fetchall()

            cur.execute("SELECT full_name, email FROM users WHERE id = %s", (user_id,))
            info = cur.fetchone()
    finally:
        con.close()

    return {
        "balance_liters": balance_liters,
        "full_name": info["full_name"],
        "email": info["email"],
        "recent_transactions": [
            {"created_at": r["created_at"], "type": r["type"],
             "amount_liters": r["amount_liters"], "balance_after": r["balance_after"],
             "note": r["note"]}
            for r in tx
        ],
    }


@router.get("/usage")
@limiter.limit("10/minute")
def get_usage(request: Request, user=Depends(get_current_user)):
    apartment_id = user["apartment_id"]

    con = get_db()
    try:
        with con.cursor() as cur:
            cur.execute("SELECT DATE(created_at) AS d, SUM(-amount_liters) AS liters "
                        "FROM transactions WHERE apartment_id = %s AND type = 'TAP' "
                        "AND created_at >= NOW() - INTERVAL 30 DAY "
                        "GROUP BY DATE(created_at) ORDER BY d",
                        (apartment_id,))
            rows = cur.fetchall()
    finally:
        con.close()

    return {"usage": [
        {"date": str(r["d"]), "liters": float(r["liters"])}
        for r in rows
    ]}


@router.post("/complete-profile")
def complete_profile(body: CompleteProfile):
    if not body.full_name.strip():
        raise HTTPException(400, "Navn skal udfyldes")
    if "@" not in body.email:
        raise HTTPException(400, "Ugyldig email")
    if not (body.new_pin.isdigit() and 4 <= len(body.new_pin) <= 6):
        raise HTTPException(400, "PIN must be exactly 4 digits")
    if not (8 <= len(body.password) <= 72):
        raise HTTPException(400, "Password must be 8-72 characters.")

    con = get_db()
    try:
        with con.cursor() as cur:
            apartment_id = _find_apartment_id(cur, body.apartment_code)
            if apartment_id is None:
                raise HTTPException(404, "Unknown apartment code")

            cur.execute("SELECT id, pin_hash, pin_salt, full_name, email FROM users "
                        "WHERE apartment_id = %s", (apartment_id,))
            user_id = None
            already_done = False
            for c in cur.fetchall():
                if check_pin(body.temp_pin, c["pin_hash"], c["pin_salt"]):
                    user_id = c["id"]
                    already_done = bool(c["full_name"] and c["email"])
                    break
            if user_id is None:
                raise HTTPException(403, "Wrong PIN")
    finally:
        con.close()


    if already_done:
        raise HTTPException(409, "Profile already completed")   # temp PIN path is closed

    new_hash, new_salt = hash_pin(body.new_pin)
    password_hash, _ = hash_pin(body.password)
    con = get_db()
    try:
        with con.cursor() as cur:
            cur.execute("UPDATE users SET full_name = %s, email = %s, "
                        "pin_hash = %s, pin_salt = %s, password_hash = %s WHERE id = %s",
                        (body.full_name.strip(), body.email.strip(),
                         new_hash, new_salt, password_hash, user_id))
        con.commit()
    finally:
        con.close()

    return {"status": "ok"}


@router.post("/login")
@limiter.limit("10/minute")
def login(request: Request, body: Login):
    con = get_db()

    try:
        with con.cursor() as cur:
            apartment_id = _find_apartment_id(cur, body.apartment_code)
            if apartment_id is None:
                raise HTTPException(404, "Unknown apartment code")

            cur.execute("SELECT id, pin_hash, pin_salt, password_hash FROM users "
                        "WHERE apartment_id = %s", (apartment_id,))
            user = cur.fetchone()

            user_id = None
            needs_onboarding = False

            if user:
                locked_ok, reason = check_lockout(user["id"])
                if not locked_ok:
                    raise HTTPException(403, "Kontoen er midlertidigt låst")

                if user["password_hash"]:
                    #onboarded: password only
                    if body.password and check_pin(body.password, user["password_hash"], ""):
                        user_id = user["id"]
                else:
                    if body.pin and check_pin(body.pin, user["pin_hash"], user["pin_salt"]):
                        user_id = user["id"]
                        needs_onboarding = True
            if user_id is None:

                if user:
                    record_failed_attempt(user["id"])
                raise HTTPException(401, "Forkert kode eller adgangskode")

            clear_attempts(user_id)
            
            token = secrets.token_hex(32)

            cur.execute("DELETE FROM sessions WHERE user_id = %s AND expires_at < NOW()", (user_id,))
            cur.execute("INSERT INTO sessions (token, user_id, expires_at) "
            "VALUES (%s, %s, DATE_ADD(NOW(), INTERVAL 30 DAY))",
            (token, user_id))


        con.commit()
    finally:
        con.close()


    return {"token": token, "apartment_code": body.apartment_code, "needs_onboarding": needs_onboarding}


@router.delete("/logout")
def logout(request: Request, user=Depends(get_current_user)):
    
    auth = request.headers.get("Authorization", "")
    token = auth[7:]
    con = get_db()
    
    try:
        with con.cursor() as cur:
            cur.execute("DELETE FROM sessions WHERE token = %s", (token,))
        con.commit()
    finally:
        con.close()

    return {"status": "ok"}

@router.post("/change-password")
@limiter.limit("5/minute")
def change_password(request: Request, body: ChangePassword, user=Depends(get_current_user)):

    if not (8 <= len(body.new_password) <= 72):
        raise HTTPException(400, "Adgangskode skal være 8-72 tegn")

    con = get_db()

    try:
        with con.cursor() as cur:
            cur.execute("SELECT password_hash FROM users WHERE id = %s", (user["id"]))

            row = cur.fetchone()

            if not row["password_hash"] or not check_pin(body.current_password, row["password_hash"], ""):
                raise HTTPException(401, "Wrong password")

            new_hash, _ = hash_pin(body.new_password)

            cur.execute("UPDATE users SET password_hash = %s WHERE id = %s", (new_hash, user["id"]))

            #log out every other session from this account
            cur.execute("DELETE FROM sessions WHERE user_id = %s AND token <> %s", (user["id"], user["token"]))

        con.commit()
    finally:
        con.close()

    return {"status": "ok"}


@router.get("/{user_id}", response_model=UserOut)
def get_user(user_id: int):
    con = get_db()
    with con.cursor() as cur:
        cur.execute("SELECT u.id, u.full_name, u.email, a.code AS apartment_code "
            "FROM users u JOIN apartments a ON a.id = u.apartment_id "
            "WHERE u.id = %s",
            (user_id,),
        )
        row = cur.fetchone()

    con.close()

    if row is None:
        raise HTTPException(404, "User not found")
    return UserOut(**row)



@router.put("/change-pin")
@limiter.limit("5/minute")
def change_pin(request: Request, body: ChangePin, user=Depends(get_current_user)):

    if not (body.new_pin.isdigit() and 4 <= len(body.new_pin) <= 6):
        raise HTTPException(400, "Pinkode skal være 4-6 cifre")


    pin_hash, pin_salt = hash_pin(body.new_pin)
    con = get_db()

    try:
        with con.cursor() as cur:
            cur.execute("UPDATE users SET pin_hash = %s, pin_salt = %s WHERE id = %s",
                        (pin_hash, pin_salt, user["id"])    
                    )

        con.commit()
    finally:
        con.close()
    return {"status": "ok"}
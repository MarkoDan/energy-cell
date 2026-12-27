import hashlib
import secrets
from datetime import datetime, timedelta
from database import get_db
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from fastapi import Request, HTTPException
import bcrypt


MAX_PIN_ATTEMPTS = 3
LOCK_MINUTES = 15


def hash_pin(pin: str) -> tuple[str, str]:
    """Returns pin_hash, pin_salt. Salt is random per user."""
    salt = bcrypt.gensalt()
    pin_hash = bcrypt.hashpw(pin.encode(), salt)
    return pin_hash.decode(), salt.decode()

def check_pin(pin: str, pin_hash: str, pin_salt: str) -> bool:
    """True if pin matches the stored hash."""
    if pin_hash.startswith("$2"):
        return bcrypt.checkpw(pin.encode(), pin_hash.encode())
    return _legacy_check(pin, pin_hash, pin_salt)

def _legacy_check(pin, pin_hash, pin_salt):
    """True if pin matches the stored hash."""
    candidate = hashlib.sha256((pin_salt + pin).encode()).hexdigest()
    return secrets.compare_digest(candidate, pin_hash)

def _get_user(user_id: int):
    con = get_db()
    with con.cursor() as cur:
        cur.execute("SELECT id, pin_hash, pin_salt, failed_attempts, locked_until "
            "FROM users WHERE id = %s",
            (user_id,))
        return cur.fetchone()


def _update_attempts(user_id: int, failed_attempts: int, locked_until):
    """Write the new attempt count and lock time back to the DB."""
    con = get_db()
    try:
        with con.cursor() as cur:
            cur.execute("UPDATE users SET failed_attempts = %s, locked_until = %s WHERE id = %s",
                (failed_attempts, locked_until, user_id))
        con.commit()
    finally:
        con.close()
        
def test():
    h, s = hash_pin("1234")
    print("hash:", h[:16], "...")
    print("salt:", s)
    print("right pin ok?", check_pin("1234", h, s))
    print("wrong pin ok?", check_pin("9999", h, s))


def verify_pin(user_id: str, pin: str) -> tuple[bool, str]:
    user = _get_user(user_id)

    if user is None:
        return False, "user_not_found"

    if user["locked_until"] is not None and user["locked_until"] > datetime.now():
        return False, "locked"

    if user["locked_until"] is not None:
        _update_attempts(user_id, 0, None)

    #wrong pin
    if not check_pin(pin, user["pin_hash"], user["pin_salt"]):
        attempts = user["failed_attempts"] + 1
        if attempts >= MAX_PIN_ATTEMPTS:
            lock_time = datetime.now() + timedelta(minutes=LOCK_MINUTES)
        else:
            lock_time = None

        _update_attempts(user_id, attempts, lock_time)
        return False, "wrong_pin"
    
    _update_attempts(user_id, 0, None)
    return True, "ok"


def get_current_user(request: Request):
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(401, "Missing token")

    token = auth[7:]

    con = get_db()
    try:
        with con.cursor() as cur:
            cur.execute("SELECT u.id, u.apartment_id, u.full_name, u.email, u.role, s.expires_at, s.token "
                        "FROM sessions s JOIN users u ON u.id = s.user_id "
                        "WHERE s.token = %s", (token,))
            row = cur.fetchone()
            
    finally:
        con.close()

    if row is None or row["expires_at"] < datetime.now():
        raise HTTPException(401, "Invalid or expired token")
    return row


# Login helpers

def check_lockout(user_id: int) -> tuple[bool, str]:
    user = _get_user(user_id)
    if user is None:
        return False, "user_not_found"
    if user["locked_until"] is not None and user["locked_until"] > datetime.now():
        return False, "locked"
    return True, "ok"


def record_failed_attempt(user_id: int):
    user = _get_user(user_id)
    attempts = user["failed_attempts"] + 1
    lock_time = None
    if attempts >= MAX_PIN_ATTEMPTS:
        lock_time = datetime.now() + timedelta(minutes=LOCK_MINUTES)
    _update_attempts(user_id, attempts, lock_time)


def clear_attempts(user_id: int):
    _update_attempts(user_id, 0, None)
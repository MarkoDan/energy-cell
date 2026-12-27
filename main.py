from fastapi import FastAPI
from routers import readings, users, apartments, accounts, tap, payments, admin, nodes, ai
from fastapi import APIRouter, HTTPException
from database import get_db
from fastapi.staticfiles import StaticFiles
from fastapi.responses import RedirectResponse
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

limiter = Limiter(key_func=get_remote_address)

app = FastAPI(title="Energy Cell API")
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

router = APIRouter()
app.include_router(readings.router)
app.include_router(users.router)
app.include_router(apartments.router)
app.include_router(accounts.router)
app.include_router(tap.router)
app.include_router(payments.router)
app.include_router(admin.router)
app.include_router(nodes.router)
app.include_router(ai.router)

app.mount("/static", StaticFiles(directory="static"), name="static")


def make_apartment_code(street_no: int, entrance: int, floor: int, letter: str) -> str:
    return f"{street_no:02d}{entrance:02d}{floor:02d}{letter.upper()}"

@app.get("/")
def root():
    return RedirectResponse("/static/buy.html")

@app.get("/admin")
def admin():
    return RedirectResponse("/static/admin.html")

@router.get("/health")
def health():
    try:
        con = get_db()
        with con.cursor() as cur:
            cur.execute("SELECT 1")
        
        con.close()
        return {"status": "ok", "db": "up"}
    except Exception as e:
        raise HTTPException(503, f"db down: {e}")



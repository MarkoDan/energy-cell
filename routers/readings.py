from fastapi import APIRouter
from pydantic import BaseModel
from database import get_db

router = APIRouter()

class Reading(BaseModel):
    temp_c: float
    humidity: float


@router.post("/readings")
def add_reading(r: Reading):
    con = get_db()
    with con.cursor() as cur:
        cur.execute(
            "INSERT INTO readings(temp_c, humidity) VALUES (%s, %s)",
            (r.temp_c, r.humidity))

    con.close()
    print(f"Saved: temp={r.temp_c}C hum={r.humidity}%")
    return {"status": "ok"}

@router.get("/readings")
def get_reading(limit: int = 50):
    con = get_db()
    with con.cursor() as cur:
        cur.execute("SELECT * FROM readings ORDER BY id DESC LIMIT %s", (limit,))
        rows = cur.fetchall()
    con.close()
    return rows

@router.get("/latest")
def get_latest():
    con = get_db()
    with con.cursor() as cur:
        cur.execute("SELECT * FROM readings ORDER BY id DESC LIMIT 1")
        row = cur.fetchone()
    con.close()
    return row or {"error": "no data yet"}
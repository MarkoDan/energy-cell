from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, EmailStr
from database import get_db
from security import hash_pin, verify_pin

router = APIRouter(prefix="/apartments", tags=["apartments"])


@router.get("/lookup")
def validate_apartment(code: str):

    con = get_db()
    with con.cursor() as cur:
        cur.execute("SELECT code FROM apartments WHERE code = %s",
        (code,),
    )
    row = cur.fetchone()
    con.close()

    if row is None:
        raise HTTPException(404, "Apartment code not found")

    return row


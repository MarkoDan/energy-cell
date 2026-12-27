from fastapi import APIRouter, HTTPException
from database import get_db
from routers.users import _find_apartment_id

router = APIRouter(prefix="/accounts", tags=["accounts"])



@router.get("/{apartment_code}/balance")
def get_balance(apartment_code: str):
    con = get_db()

    with con.cursor() as cur:
        cur.execute("SELECT a.balance_liters FROM accounts" \
        " a JOIN apartments ap ON ap.id = a.apartment_id " \
        "WHERE ap.code = %s",
        (apartment_code,),
    )
    row = cur.fetchone()
    con.close()

    if row is None:
        raise HTTPException(404, "Cannot find balance and transactions")
    
    return row


@router.get("/{apartment_code}/history")
def get_history(apartment_code: str):

    con = get_db()

    with con.cursor() as cur:
        apartment_id = _find_apartment_id(cur, apartment_code)
        
        if apartment_id is None:
            con.close()
            raise HTTPException(404, "Apartment code not found")
        
        cur.execute("SELECT id, type, amount_liters, balance_after, " \
        "note, created_at FROM transactions WHERE" \
        " apartment_id = %s ORDER BY created_at DESC",
        (apartment_id,),
        
    )
    rows = cur.fetchall()
    con.close()

    return rows
import os
import stripe
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
import pymysql
from database import get_db
from routers.users import _find_apartment_id
from slowapi import Limiter, _rate_limit_exceeded_handler
from security import get_remote_address, get_current_user
from fastapi import Depends

router = APIRouter(prefix="/payments", tags=["payments"])
stripe.api_key = os.environ["STRIPE_SECRET"]

limiter = Limiter(key_func=get_remote_address)

class CheckoutRequest(BaseModel):
    liters: float


@router.post("/webhook")
async def webhook(request: Request):
    payload = await request.body()
    sig = request.headers.get("stripe-signature")
    try:
        event = stripe.Webhook.construct_event(
            payload, sig, os.environ["STRIPE_WEBHOOK_SECRET"]
        )

    except stripe.SignatureVerificationError:
        raise HTTPException(400, "Bad signature")

    # Stripe now sends "thin events": the payload only carries the
    # event id, type, and the id of the related object. We must fetch
    # the Checkout Session ourselves to get metadata/amount.
    if event.type == "v1.checkout.session.completed":
        session = stripe.checkout.Session.retrieve(event.related_object.id)
        event_id = event.id
    elif event.type == "checkout.session.completed":
        session = event.data.object
        event_id = event.id
    else:
        return {"received": True}
    
    apartment_id = int(session["metadata"]["apartment_id"])
    liters = float(session["metadata"]["liters"])
    amount_dkk = session["amount_total"] / 100

    con = get_db()
    try:
        with con.cursor() as cur:
            result = apply_deposit(
                cur, event_id, apartment_id, amount_dkk, liters
            )
        con.commit()
    finally:
        con.close()

    return {"received": True}


def apply_deposit(cur, event_id: str, apartment_id: int, amount_dkk: float, liters: float):

    try:
        cur.execute("INSERT INTO deposit_events "
                "(stripe_event_id, apartment_id, amount_dkk, liters) "
                "VALUES (%s, %s, %s, %s)",
                (event_id, apartment_id, amount_dkk, liters),
        )
    except pymysql.err.IntegrityError:
        return {"status": "duplicate", "credited_liters": 0}

    cur.execute(
            "UPDATE accounts SET balance_liters = balance_liters + %s "
            "WHERE apartment_id = %s",
            (liters, apartment_id)
    )
    cur.execute(
        "SELECT balance_liters FROM accounts WHERE apartment_id = %s",
        (apartment_id,),
    )

    new_balance = cur.fetchone()["balance_liters"]
    cur.execute(
        "INSERT INTO transactions (apartment_id, user_id, tap_session_id, type, amount_liters, balance_after, note) "
        "VALUES (%s, NULL, NULL, 'DEPOSIT', %s, %s, %s)",
        (apartment_id, liters, new_balance, f"Stripe {amount_dkk:.2f} DKK")
    )
    return {"status": "credited", "credited_liters": liters, "balance_after": new_balance}



@router.post("/checkout")
@limiter.limit("20/minute")
def checkout(request: Request, body: CheckoutRequest, user=Depends(get_current_user)):

    con = get_db()
    apartment_id = user["apartment_id"]
    if apartment_id is None:
        con.close()
        raise HTTPException(404, "Uknown apartment code")
    try:
        with con.cursor() as cur:
            
            # guard 1. daily purchase cap
            cur.execute("SELECT cfg_value FROM config WHERE cfg_key = 'MAX_PURCHASE_PER_DAY'")
            row = cur.fetchone()
            if row:
                max_daily = float(row["cfg_value"])
            else:
                max_daily = 20

            cur.execute("SELECT COALESCE(SUM(liters), 0) AS bought FROM deposit_events "
            "WHERE apartment_id = %s AND created_at >= CURDATE()",
            (apartment_id,))

            bought_today = float(cur.fetchone()["bought"])

            if body.liters > max_daily - bought_today:
                raise HTTPException(409, f"Daglig grænse: max {max_daily:.0f} L/døgn "
                    f"(du har købt {bought_today:.1f} L i dag)")

            # guard 2. balance cap, no stockpiling credit
            cur.execute("SELECT cfg_value FROM config WHERE cfg_key = 'MAX_BALANCE_LITERS'")
            row = cur.fetchone()
            if row:
                max_balance = float(row["cfg_value"])
            else:
                max_balance = 100.0

            cur.execute("SELECT balance_liters FROM accounts WHERE apartment_id = %s",
            (apartment_id,))
            row = cur.fetchone()
            if row:
                balance = float(row["balance_liters"])
            else:
                balance = 0.0

            if balance + body.liters > max_balance:
                raise HTTPException(409, f"Maks saldo: {max_balance:.0f} L (din saldo er {balance:.1f}L)")
            

    finally:
        con.close()

    price = float(os.environ["PRICE_PER_LITER_DKK"])
    ore_total = int(round(body.liters * price * 100))

    session = stripe.checkout.Session.create(
        mode="payment",
        success_url="http://localhost:8000/static/success.html",
        cancel_url="http://localhost:8000/static/cancel.html",
        line_items=[{
            "price_data": {
                "currency": "dkk",
                "unit_amount": ore_total,
                "product_data": {"name": "Diesel deposit"},
            },
            "quantity": 1,
        }],
        metadata={"apartment_id": str(apartment_id), "liters": str(body.liters)},
    )
    return {"checkout_url": session.url}

@router.get("/price")
def get_price():
    price_per_liter = os.environ["PRICE_PER_LITER_DKK"]

    return {"price_per_liter_dkk": float(price_per_liter)}
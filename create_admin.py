from database import get_db
from security import hash_pin

PASSWORD = "Admin123!"   # 8+ chars — and actually change it after first login

h, s = hash_pin(PASSWORD)

con = get_db()
try:
    with con.cursor() as cur:
        cur.execute(
            "INSERT INTO users (apartment_id, full_name, email, pin_hash, pin_salt, password_hash, role) "
            "VALUES (NULL, 'Diesel Admin', 'admin@diesel.local', %s, %s, %s, 'admin')",
            (h, s, h)
        )
    con.commit()
    print("admin created")
finally:
    con.close()
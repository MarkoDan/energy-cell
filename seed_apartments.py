from database import get_db
from main import make_apartment_code
from security import hash_pin
import secrets

apartments_and_pins = []
con = get_db()
try:
    with con.cursor() as cur:
        for entrance in range(1, 6):
            for floor in range(0, 6):
                for letter in "ABCD":
                    code = make_apartment_code(27, entrance, floor, letter)
                    cur.execute(
                        "INSERT IGNORE INTO apartments (code, entrance, floor, letter) VALUES (%s, %s, %s, %s)",
                        (code, entrance, floor, letter),
                    )

                    cur.execute("SELECT id FROM apartments WHERE code = %s", (code,))
                    row = cur.fetchone()

                    apt_id = row["id"] if row else None

                    if apt_id:
                        temp_pin = f"{secrets.randbelow(1_000_000):06d}"
                        pin_hash, pin_salt = hash_pin(temp_pin)

                        cur.execute(
                            "INSERT IGNORE INTO users (apartment_id, full_name, email, pin_hash, pin_salt) "
                            "VALUES (%s, '', %s, %s, %s)",
                            (apt_id, f"{code.lower()}@letter.local", pin_hash, pin_salt),
                        )
                        if cur.rowcount == 1:
                            apartments_and_pins.append((code, temp_pin))
                            cur.execute(
                                "INSERT INTO accounts (apartment_id, balance_liters) VALUES (%s, 0.00)",
                                (apt_id,),
                            )

    con.commit()

finally:
    con.close()


#prints out the aparatments code and pins for each apartment
for code, pin in apartments_and_pins:
    print(f"{code}: {pin}")

print(f"seeded {len(apartments_and_pins)} apartment")
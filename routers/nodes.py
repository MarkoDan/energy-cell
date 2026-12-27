from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from database import get_db

router = APIRouter(prefix="/nodes", tags=["nodes"])


class Heartbeat(BaseModel):
    node_key: str


@router.post("/heartbeat")
def heartbeat(body: Heartbeat):
    con = get_db()
    try:
        with con.cursor() as cur:
            cur.execute("UPDATE nodes SET last_seen = NOW() "
                        "WHERE node_key = %s", (body.node_key,))
            if cur.rowcount == 0:
                con.close()
                raise HTTPException(404, "Unknown node")
            # carry the config down to the node, every beat
            cur.execute("SELECT cfg_key, cfg_value FROM config")
            cfg = {r["cfg_key"]: r["cfg_value"] for r in cur.fetchall()}
        con.commit()
    finally:
        con.close()
    return {"config": cfg}

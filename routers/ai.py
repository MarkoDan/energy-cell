from fastapi import APIRouter, Depends
from pydantic import BaseModel
from security import get_current_user
from slowapi import Limiter
from slowapi.util import get_remote_address
from fastapi import Request
from ai_agent import build_agent
from langchain_core.messages import AIMessage


router = APIRouter(prefix="/ai", tags=["ai"])
limiter = Limiter(key_func=get_remote_address)

class Chat(BaseModel):
    question: str

@router.post("/chat")
@limiter.limit("30/minute")
def ai_chat(request: Request, body: Chat, user=Depends(get_current_user)):

    agent = build_agent(user["token"])
    config = {"configurable": {"thread_id": f"user-{user['id']}"}}
    answer = ""

    for chunk in agent.stream({"messages": ["human", body.question]}, config, stream_mode="values"):
        msg = chunk["messages"][-1]
        print("STEP:", type(msg).__name__, "|", repr(msg.content)[:160], flush=True)

        if isinstance(msg, AIMessage) and isinstance(msg.content, str) and msg.content:
            answer = msg.content
            return {"answer": answer}

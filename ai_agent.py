import os
from langchain_openai import ChatOpenAI
from langchain_community.document_loaders import TextLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_chroma import Chroma
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnablePassthrough
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_core.tools import tool
from langchain.agents import create_agent
from langchain_core.output_parsers import StrOutputParser
from langgraph.checkpoint.memory import MemorySaver
import requests


llm = ChatOpenAI(
    model="nvidia/nemotron-3.5-super-vl:free",
    # api_key=os.environ["OPENROUTER_API_KEY"],
    api_key = os.environ["OPENROUTER_API_KEY"],
    base_url="https://openrouter.ai/api/v1",
    max_tokens=1024,
)

loader = TextLoader("faq.md", encoding="UTF-8")

data = loader.load()

ct_splitter = RecursiveCharacterTextSplitter(
    chunk_size=300,
    chunk_overlap=50,
)

docs = ct_splitter.split_documents(data)

embedding_function = HuggingFaceEmbeddings(model_name="all-MiniLM-L6-v2")


if os.path.exists("persist_dir"):
    
    vectorstore = Chroma(persist_directory="persist_dir",
    embedding_function=embedding_function)

else:
    vectorstore = Chroma.from_documents(
        docs,
        embedding_function=embedding_function,
        persist_directory="persist_dir"
    )

retriever = vectorstore.as_retriever(
    search_type="similarity",
    search_kwargs={"k": 4}
)

message = """Answer the following question using the context provided.
If the answer is not in the context, say you don't know.

Context:
{context}

Question:
{question}

Answer:"""

prompt_template = ChatPromptTemplate.from_messages([("human", message)])

def format_docs(docs):
    return "\n\n".join(d.page_content for d in docs)

def make_balance_tool(token: str):
    @tool
    def get_my_balance() -> str:
        """Look up the current resident's balance and recent usage. 
        Only call with the resident's own session token."""
        response = requests.get("http://localhost:8000/users/summary",
                            headers={"Authorization": f"Bearer {token}"})
        
        data = response.json()
        return f"Saldo {data['balance_liters']:.2f}"
    return get_my_balance

def make_history_tool(token: str):
    @tool
    def get_my_history() -> str:
        response = requests.get("http://localhost:8000/users/summary", headers={"Authorization": f"Bearer {token}"})

        if not response.ok:
            return "Could not fetch history right now."

        data = response.json().get("recent_transactions", [])[:5]
        if not data:
            return "No transactions yet."

        lines = [f"{t['created_at'][:10]}: {t['type']} {t['amount_liters']:.2f} L (saldo {t['balance_after']:.2f})"
                for t in data]
        return "\n".join(lines)

    return get_my_history

rag_chain = ({"context": retriever | format_docs, "question": RunnablePassthrough()}
             | prompt_template
             | llm
             | StrOutputParser())

@tool
def search_document(question: str) -> str:
    """Search the document about the diesel on demand project,
    and answer questions about how things work."""
    return rag_chain.invoke(question)


def build_agent(token: str):
    return create_agent(
        llm, [search_document, make_balance_tool(token), make_history_tool(token)], 
        checkpointer=MemorySaver(),
        system_prompt=(
            "You are a support assistant for Diesel on Demand."
            "Answer only questions regarding the service; for anything else, kindly state that you do not know"
            "and refer the user to the administrator."
        ),
    )


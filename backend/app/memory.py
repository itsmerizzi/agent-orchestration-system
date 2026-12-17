import os
import pathlib

import chromadb
from langchain_core.tools import tool

# Chroma's default embedding function (all-MiniLM-L6-v2 on ONNX, runs inside this process, no Ollama).
COSINE = {"hnsw:space": "cosine"}
MAX_DISTANCE = 0.6  # incidents farther than this are not "similar"; tuned on the demo data
RUNBOOKS_DIR = pathlib.Path(os.environ.get("RUNBOOKS_DIR", "/app/data/runbooks"))

_client = None


def client():
    global _client
    if _client is None:
        _client = chromadb.HttpClient(host=os.environ.get("CHROMA_HOST", "chroma"), port=8000)
    return _client


def set_client(c) -> None:
    """Tests use an in-memory client instead of the chroma service."""
    global _client
    _client = c


def index_runbooks(directory: pathlib.Path = RUNBOOKS_DIR) -> int:
    """Upsert every runbook file (id = file name), so running it again changes nothing. Returns the count."""
    files = sorted(directory.glob("*.md"))
    if files:
        client().get_or_create_collection("runbooks", metadata=COSINE).upsert(
            ids=[f.name for f in files],
            documents=[f.read_text() for f in files],
        )
    return len(files)


def runbook_results(query: str, n: int = 2) -> list[str]:
    col = client().get_or_create_collection("runbooks", metadata=COSINE)
    return col.query(query_texts=[query], n_results=n)["documents"][0] if col.count() else []


@tool
def search_runbooks(query: str) -> str:
    """Search the runbooks by symptoms or topic and return the best matching runbooks (title, symptoms, steps)."""
    return "\n\n---\n\n".join(runbook_results(query)) or "no runbooks found"


def save_incident(thread_id: str, question: str, summary: str, action: str, status: str, note: str) -> None:
    """Store a resolved incident (one with a human decision). Same thread saved twice keeps one entry."""
    client().get_or_create_collection("incidents", metadata=COSINE).upsert(
        ids=[thread_id],
        # the text that is matched against future alerts: the question and what the investigation found
        documents=[f"{question}\n{summary}"],
        metadatas=[{"action": action, "decision": status, "note": note}],
    )


def recall_similar_incidents(query: str, n: int = 2) -> list[str]:
    col = client().get_or_create_collection("incidents", metadata=COSINE)
    if not col.count():
        return []
    r = col.query(query_texts=[query], n_results=n)
    return [
        f"{doc} | proposed {m['action']}, human {m['decision']}" + (f" ({m['note']})" if m["note"] else "")
        for doc, m, d in zip(r["documents"][0], r["metadatas"][0], r["distances"][0])
        if d <= MAX_DISTANCE
    ]

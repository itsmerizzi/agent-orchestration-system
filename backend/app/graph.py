from typing import TypedDict

from langgraph.graph import END, START, StateGraph

WORKERS = ["worker"]

SUPERVISOR_PROMPT = (
    "You are the supervisor of an incident triage team (DevOps). "
    f"Available agents: {', '.join(WORKERS)}. "
    "Pick the agent that should handle the request below. "
    "Reply with only the agent name.\n\nRequest: "
)
WORKER_PROMPT = (
    "You are a DevOps incident triage assistant. Answer the request briefly and clearly.\n\nRequest: "
)


def _text(msg) -> str:
    # some qwen3 builds always think and leak the reasoning before </think>; keep only the answer
    return msg.content.split("</think>")[-1].strip()


class State(TypedDict, total=False):
    question: str
    next: str
    answer: str


def build_graph(supervisor_llm, worker_llm):
    def supervisor(state: State) -> State:
        reply = _text(supervisor_llm.invoke(SUPERVISOR_PROMPT + state["question"]))
        # shortcut: unknown reply falls back to the only worker, revisit when there are several workers
        choice = next((w for w in WORKERS if w in reply.lower()), WORKERS[0])
        return {"next": choice}

    def worker(state: State) -> State:
        return {"answer": _text(worker_llm.invoke(WORKER_PROMPT + state["question"]))}

    g = StateGraph(State)
    g.add_node("supervisor", supervisor)
    g.add_node("worker", worker)
    g.add_edge(START, "supervisor")
    g.add_conditional_edges("supervisor", lambda s: s["next"], {w: w for w in WORKERS})
    g.add_edge("worker", END)
    return g.compile()

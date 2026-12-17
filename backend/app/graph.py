import logging
from typing import TypedDict

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph

from app.tools import TOOLS

log = logging.getLogger("agents")

AGENTS = {
    "logs": "investigates alerts, service status and logs in the database",
    "worker": "answers general DevOps questions",
}
MAX_TOOL_STEPS = 5

SUPERVISOR_PROMPT = (
    "You are the supervisor of an incident triage team (DevOps). Available agents:\n"
    + "\n".join(f"- {name}: {desc}" for name, desc in AGENTS.items())
    + "\nPick the agent that should handle the request below. Reply with only the agent name.\n\nRequest: "
)
WORKER_PROMPT = (
    "You are a DevOps incident triage assistant. Answer the request briefly and clearly.\n\nRequest: "
)
LOGS_PROMPT = (
    "You are a logs investigator. Use the tools to fetch real data about alerts, services and logs; "
    "never guess. Check the alert, then the service, then search its logs. "
    "Then answer briefly with the likely cause, based only on the data."
)


def _text(msg) -> str:
    # some qwen3 builds always think and leak the reasoning before </think>; keep only the answer
    return msg.content.split("</think>")[-1].strip()


class State(TypedDict, total=False):
    question: str
    next: str
    answer: str


def build_graph(supervisor_llm, worker_llm, logs_llm):
    def supervisor(state: State) -> State:
        reply = _text(supervisor_llm.invoke(SUPERVISOR_PROMPT + state["question"])).lower()
        # shortcut: unknown reply falls back to the general worker, revisit with a retry or escalation
        return {"next": next((a for a in AGENTS if a in reply), "worker")}

    def worker(state: State) -> State:
        return {"answer": _text(worker_llm.invoke(WORKER_PROMPT + state["question"]))}

    def logs(state: State) -> State:
        llm = logs_llm.bind_tools(list(TOOLS.values()))
        messages = [SystemMessage(LOGS_PROMPT), HumanMessage(state["question"])]
        for _ in range(MAX_TOOL_STEPS):
            reply = llm.invoke(messages)
            messages.append(reply)
            if not reply.tool_calls:
                return {"answer": _text(reply)}
            for call in reply.tool_calls:
                log.info("tool call: %s(%s)", call["name"], call["args"])
                result = TOOLS[call["name"]].invoke(call["args"]) if call["name"] in TOOLS else "unknown tool"
                log.info("tool result: %s", result)
                messages.append(ToolMessage(result, tool_call_id=call["id"]))
        return {"answer": "Stopped: too many tool calls without a final answer."}

    g = StateGraph(State)
    g.add_node("supervisor", supervisor)
    g.add_node("worker", worker)
    g.add_node("logs", logs)
    g.add_edge(START, "supervisor")
    g.add_conditional_edges("supervisor", lambda s: s["next"], {a: a for a in AGENTS})
    g.add_edge("worker", END)
    g.add_edge("logs", END)
    return g.compile()

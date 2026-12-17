import logging
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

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
    # conversation so far (questions, answers, tool calls and results); persisted per thread_id by the checkpointer
    messages: Annotated[list, add_messages]


def _transcript(messages) -> str:
    turns = [m for m in messages if m.type in ("human", "ai") and m.content]
    return "\n".join(f"{'User' if m.type == 'human' else 'Assistant'}: {m.content}" for m in turns)


def build_graph(supervisor_llm, worker_llm, logs_llm, checkpointer=None):
    def supervisor(state: State) -> State:
        history = state.get("messages", [])
        prompt = SUPERVISOR_PROMPT + state["question"]
        if history:
            prompt = SUPERVISOR_PROMPT.replace("the request below", "the new request below, given the conversation so far") + (
                f"{_transcript(history)}\n\nNew request: {state['question']}"
            )
        reply = _text(supervisor_llm.invoke(prompt)).lower()
        # shortcut: unknown reply falls back to the general worker, revisit with a retry or escalation
        return {"next": next((a for a in AGENTS if a in reply), "worker"), "messages": [HumanMessage(state["question"])]}

    def worker(state: State) -> State:
        answer = _text(worker_llm.invoke([SystemMessage(WORKER_PROMPT), *state["messages"]]))
        return {"answer": answer, "messages": [AIMessage(answer)]}

    def logs(state: State) -> State:
        llm = logs_llm.bind_tools(list(TOOLS.values()))
        # the tool calls and results stay in the thread, so follow-up questions can use the data
        messages = [SystemMessage(LOGS_PROMPT), *state["messages"]]
        start = len(messages)
        for _ in range(MAX_TOOL_STEPS):
            reply = llm.invoke(messages)
            messages.append(reply)
            if not reply.tool_calls:
                answer = _text(reply)
                return {"answer": answer, "messages": [*messages[start:-1], AIMessage(answer)]}
            for call in reply.tool_calls:
                log.info("tool call: %s(%s)", call["name"], call["args"])
                result = TOOLS[call["name"]].invoke(call["args"]) if call["name"] in TOOLS else "unknown tool"
                log.info("tool result: %s", result)
                messages.append(ToolMessage(result, tool_call_id=call["id"]))
        answer = "Stopped: too many tool calls without a final answer."
        return {"answer": answer, "messages": [*messages[start:], AIMessage(answer)]}

    g = StateGraph(State)
    g.add_node("supervisor", supervisor)
    g.add_node("worker", worker)
    g.add_node("logs", logs)
    g.add_edge(START, "supervisor")
    g.add_conditional_edges("supervisor", lambda s: s["next"], {a: a for a in AGENTS})
    g.add_edge("worker", END)
    g.add_edge("logs", END)
    return g.compile(checkpointer=checkpointer)

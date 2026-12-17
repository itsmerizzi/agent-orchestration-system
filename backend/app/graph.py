import logging
import re
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import interrupt

from app.tools import TOOLS, service_tier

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
ACTIONS = ("restart", "rollback", "scale_up", "none")
DESTRUCTIVE = {"restart", "rollback"}  # on a critical service these always need a human
PROPOSE_PROMPT = (
    "Based on the investigation below, propose at most one remediation action. "
    "Reply with only `<action> <service>`, where action is one of: restart, rollback, scale_up, none. "
    "Example: restart checkout-api\n\nInvestigation: "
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
    action: dict  # proposed action: {"action": ..., "service": ...}
    decision: dict  # {"status": "approved" | "rejected" | "not_required", "note": ...}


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

    def propose(state: State) -> State:
        reply = _text(logs_llm.invoke(PROPOSE_PROMPT + state["answer"])).lower()
        action = next((a for a in ACTIONS if a in reply), "none")
        service = re.search(r"[a-z0-9]+(?:-[a-z0-9]+)+", reply.replace(action, ""))
        log.info("proposed action: %s", reply.strip())
        return {"action": {"action": action, "service": service.group() if service else None}}

    def escalate(state: State) -> State:
        action = state["action"]
        # deterministic rule, the model never decides whether a human is needed
        if action["action"] in DESTRUCTIVE and service_tier(action["service"]) == "critical":
            log.info("escalating to a human: %s on critical service %s", action["action"], action["service"])
            decision = interrupt(
                {
                    "reason": f"{action['action']} on critical service {action['service']}",
                    "action": action,
                    "summary": state["answer"],
                    "options": ["approve", "reject"],
                }
            )
            return {"decision": decision}
        return {"decision": {"status": "not_required", "note": ""}}

    def report(state: State) -> State:
        action, decision = state["action"], state["decision"]
        line = f"Proposed action: {action['action']} {action['service']}."
        if decision["status"] == "approved":
            line += " Human decision: approved. Action recorded (nothing is executed in this demo)."
        elif decision["status"] == "rejected":
            line += " Human decision: rejected. Action NOT taken."
        else:
            line += " No human approval required; action recorded (nothing is executed in this demo)."
        if decision.get("note"):
            line += f" Note: {decision['note']}"
        answer = f"{state['answer']}\n\n{line}"
        return {"answer": answer, "messages": [AIMessage(line)]}

    g = StateGraph(State)
    g.add_node("supervisor", supervisor)
    g.add_node("worker", worker)
    g.add_node("logs", logs)
    g.add_node("propose", propose)
    g.add_node("escalate", escalate)
    g.add_node("report", report)
    g.add_edge(START, "supervisor")
    g.add_conditional_edges("supervisor", lambda s: s["next"], {a: a for a in AGENTS})
    g.add_edge("worker", END)
    g.add_edge("logs", "propose")
    g.add_conditional_edges("propose", lambda s: "end" if s["action"]["action"] == "none" or not s["action"]["service"] else "escalate", {"end": END, "escalate": "escalate"})
    g.add_edge("escalate", "report")
    g.add_edge("report", END)
    return g.compile(checkpointer=checkpointer)

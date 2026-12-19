import logging
import time
import re
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.config import get_stream_writer
from langgraph.errors import GraphInterrupt
from langgraph.types import interrupt

from app.logs import event, run_id_var
from app.memory import search_runbooks
from app.tools import TOOLS, service_tier

log = logging.getLogger("agents")

AGENTS = {
    "logs": "investigates a specific alert id or service by reading its status and logs in the database",
    "runbooks": "answers how-to, procedure and \"how do I fix/handle X\" questions from the stored runbooks (no alert id needed)",
    "worker": "answers general DevOps questions",
}
MAX_TOOL_STEPS = 5  # default step limit: model calls of one tool agent before a human is asked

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
RUNBOOKS_PROMPT = (
    "You answer from the team's runbooks. Call search_runbooks with the symptoms or topic, then answer briefly "
    "using only what the runbooks say, and name the runbook you used. If nothing matches, say so."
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
    recalled: list  # similar past incidents from long-term memory, shown to the supervisor
    limit_hit: bool  # a tool agent hit the step limit; the run goes to a human instead of continuing


def _transcript(messages) -> str:
    turns = [m for m in messages if m.type in ("human", "ai") and m.content]
    return "\n".join(f"{'User' if m.type == 'human' else 'Assistant'}: {m.content}" for m in turns)


def timed(name, fn):
    """Wrap a node: sets the run id for the logs and logs one `node` event with its duration and outcome."""

    def node(state: State, config: RunnableConfig) -> State:
        run_id_var.set(config.get("configurable", {}).get("thread_id"))
        start, outcome = time.monotonic(), "done"
        try:
            return fn(state, config) if "config" in fn.__code__.co_varnames[: fn.__code__.co_argcount] else fn(state)
        except GraphInterrupt:
            outcome = "paused"  # waiting for a human, not an error
            raise
        except Exception:
            outcome = "error"
            raise
        finally:
            event(log, "node", node=name, outcome=outcome, duration_ms=round((time.monotonic() - start) * 1000))

    return node


def build_graph(supervisor_llm, worker_llm, logs_llm, checkpointer=None, runbooks_llm=None, memory=None, max_steps=MAX_TOOL_STEPS):
    """`memory` is the app.memory module (or a stand-in); without it the graph has no long-term memory."""

    def supervisor(state: State) -> State:
        history = state.get("messages", [])
        recalled = memory.recall_similar_incidents(state["question"]) if memory else []
        prompt = SUPERVISOR_PROMPT + state["question"]
        if history:
            prompt = SUPERVISOR_PROMPT.replace("the request below", "the new request below, given the conversation so far") + (
                f"{_transcript(history)}\n\nNew request: {state['question']}"
            )
        if recalled:
            prompt = prompt.replace(
                "Reply with only the agent name.",
                "Similar past incidents (with the human decision) are given for context. Reply with only the agent name.",
            ) + "\n\nSimilar past incidents:\n" + "\n".join(f"- {r}" for r in recalled)
            event(log, "recalled_incidents", count=len(recalled))
        reply = _text(supervisor_llm.invoke(prompt)).lower()
        # shortcut: unknown reply falls back to the general worker, revisit with a retry or escalation
        return {
            "next": next((a for a in AGENTS if a in reply), "worker"),
            "messages": [HumanMessage(state["question"])],
            "recalled": recalled,
            "limit_hit": False,
        }

    def worker(state: State) -> State:
        answer = _text(worker_llm.invoke([SystemMessage(WORKER_PROMPT), *state["messages"]]))
        return {"answer": answer, "messages": [AIMessage(answer)]}

    def tool_agent(base_llm, tools, prompt):
        def node(state: State) -> State:
            llm = base_llm.bind_tools(list(tools.values()))
            # the tool calls and results stay in the thread, so follow-up questions can use the data
            messages = [SystemMessage(prompt), *state["messages"]]
            start = len(messages)
            for _ in range(max_steps):
                reply = llm.invoke(messages)
                messages.append(reply)
                if not reply.tool_calls:
                    answer = _text(reply)
                    return {"answer": answer, "messages": [*messages[start:-1], AIMessage(answer)]}
                for call in reply.tool_calls:
                    event(log, "tool_call", tool=call["name"], args=call["args"])
                    get_stream_writer()({"name": call["name"], "args": call["args"]})
                    result = tools[call["name"]].invoke(call["args"]) if call["name"] in tools else "unknown tool"
                    event(log, "tool_result", tool=call["name"], result=result)
                    messages.append(ToolMessage(result, tool_call_id=call["id"]))
            answer = f"Stopped: step limit ({max_steps} model calls) reached without a final answer."
            return {"answer": answer, "messages": [*messages[start:], AIMessage(answer)], "limit_hit": True}

        return node

    logs = tool_agent(logs_llm, TOOLS, LOGS_PROMPT)
    runbooks = tool_agent(runbooks_llm, {"search_runbooks": search_runbooks}, RUNBOOKS_PROMPT) if runbooks_llm else worker

    def propose(state: State) -> State:
        reply = _text(logs_llm.invoke(PROPOSE_PROMPT + state["answer"])).lower()
        action = next((a for a in ACTIONS if a in reply), "none")
        service = re.search(r"[a-z0-9]+(?:-[a-z0-9]+)+", reply.replace(action, ""))
        event(log, "proposed_action", reply=reply.strip())
        return {"action": {"action": action, "service": service.group() if service else None}}

    def escalate(state: State) -> State:
        action = state["action"]
        # deterministic rule, the model never decides whether a human is needed
        if action["action"] in DESTRUCTIVE and service_tier(action["service"]) == "critical":
            event(log, "escalating", action=action["action"], service=action["service"])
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

    def limit(state: State) -> State:
        # a looping agent is never trusted to continue on its own: a human sees the partial result
        decision = interrupt(
            {
                "reason": f"step limit reached ({max_steps} model calls) without a final answer",
                "action": None,
                "summary": state["answer"],
                "options": ["approve", "reject"],
            }
        )
        line = f"Step limit reached; human decision: {decision['status']}."
        if decision.get("note"):
            line += f" Note: {decision['note']}"
        return {"answer": f"{state['answer']}\n\n{line}", "decision": decision, "messages": [AIMessage(line)]}

    def report(state: State, config: RunnableConfig) -> State:
        action, decision = state["action"], state["decision"]
        if memory and decision["status"] in ("approved", "rejected"):
            memory.save_incident(
                config["configurable"]["thread_id"], state["question"], state["answer"],
                f"{action['action']} {action['service']}", decision["status"], decision.get("note", ""),
            )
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
    g.add_node("supervisor", timed("supervisor", supervisor))
    g.add_node("worker", timed("worker", worker))
    g.add_node("logs", timed("logs", logs))
    g.add_node("runbooks", timed("runbooks", runbooks))
    g.add_node("propose", timed("propose", propose))
    g.add_node("escalate", timed("escalate", escalate))
    g.add_node("report", timed("report", report))
    g.add_edge(START, "supervisor")
    g.add_conditional_edges("supervisor", lambda s: s["next"], {a: a for a in AGENTS})
    g.add_node("limit", timed("limit", limit))
    g.add_edge("worker", END)
    g.add_conditional_edges("runbooks", lambda s: "limit" if s["limit_hit"] else "end", {"limit": "limit", "end": END})
    g.add_conditional_edges("logs", lambda s: "limit" if s["limit_hit"] else "propose", {"limit": "limit", "propose": "propose"})
    g.add_edge("limit", END)
    g.add_conditional_edges("propose", lambda s: "end" if s["action"]["action"] == "none" or not s["action"]["service"] else "escalate", {"end": END, "escalate": "escalate"})
    g.add_edge("escalate", "report")
    g.add_edge("report", END)
    return g.compile(checkpointer=checkpointer)

import argparse
import logging
import os
import uuid

import yaml
from langchain_ollama import ChatOllama
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command

from app import memory
from app.graph import build_graph


def make_llm(model: str) -> ChatOllama:
    # reasoning=False skips qwen3's thinking phase, which is very slow on CPU
    return ChatOllama(
        model=model,
        base_url=os.environ.get("OLLAMA_BASE_URL", "http://ollama:11434"),
        reasoning=False,
        client_kwargs={"timeout": float(os.environ.get("MODEL_TIMEOUT_SECONDS", 300))},  # a hung model call fails (and is retried) instead of blocking the worker
    )


def pending(graph, saver) -> dict:
    """thread id -> interrupt payload for every thread paused for a human."""
    # shortcut: scans every thread's latest checkpoint, fine for a demo, index it when there are many threads
    threads = {c.config["configurable"]["thread_id"] for c in saver.list(None)}
    found = {}
    for t in sorted(threads):
        for task in graph.get_state({"configurable": {"thread_id": t}}).tasks:
            for i in task.interrupts:
                found[t] = i.value
    return found


def show(thread_id: str, result: dict) -> None:
    print(f"[thread {thread_id}]")
    if "__interrupt__" in result:
        p = result["__interrupt__"][0].value
        print(f"[paused: waiting for a human to approve or reject: {p['reason']}]")
        print(f"Approve: docker compose run --rm app --approve {thread_id}")
        print(f"Reject:  docker compose run --rm app --reject {thread_id}")
        return
    for r in result.get("recalled", []):
        print(f"[recalled similar incident: {r}]")
    print(f"[supervisor -> {result['next']}]")
    print(result["answer"])


def main() -> None:
    parser = argparse.ArgumentParser(prog="docker compose run --rm app")
    parser.add_argument("--thread", help="conversation id to continue; a new one is created when omitted")
    parser.add_argument("--pending", action="store_true", help="list runs waiting for a human decision")
    parser.add_argument("--approve", metavar="THREAD", help="approve the pending escalation of a thread and resume it")
    parser.add_argument("--reject", metavar="THREAD", help="reject the pending escalation of a thread and resume it")
    parser.add_argument("--note", default="", help="optional note stored with the decision (with --approve/--reject)")
    parser.add_argument("question", nargs="*")
    args = parser.parse_args()
    if not (args.question or args.pending or args.approve or args.reject):
        parser.error("give a question, --pending, --approve THREAD or --reject THREAD")
    with open(os.environ.get("AGENTS_CONFIG", "/app/config/agents.yaml")) as f:
        config = yaml.safe_load(f)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    llms = [make_llm(config[a]["model"]) for a in ("supervisor", "worker", "logs")]
    logging.info("indexed %d runbooks", memory.index_runbooks())  # idempotent upsert
    with PostgresSaver.from_conn_string(os.environ["DATABASE_URL"]) as saver:
        saver.setup()  # creates the checkpoint tables on first use
        graph = build_graph(*llms, checkpointer=saver, runbooks_llm=make_llm(config["runbooks"]["model"]), memory=memory)
        if args.pending:
            waiting = pending(graph, saver)
            for t, p in waiting.items():
                print(f"{t}  {p['reason']}")
            print(f"{len(waiting)} pending")
            return
        if args.approve or args.reject:
            thread_id, status = (args.approve, "approved") if args.approve else (args.reject, "rejected")
            if thread_id not in pending(graph, saver):
                parser.error(f"thread {thread_id} has no pending escalation")
            result = graph.invoke(
                Command(resume={"status": status, "note": args.note}), {"configurable": {"thread_id": thread_id}}
            )
        else:
            thread_id = args.thread or str(uuid.uuid4())
            result = graph.invoke({"question": " ".join(args.question)}, {"configurable": {"thread_id": thread_id}})
    show(thread_id, result)


if __name__ == "__main__":
    main()

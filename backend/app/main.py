import argparse
import logging
import os
import uuid

import yaml
from langchain_ollama import ChatOllama
from langgraph.checkpoint.postgres import PostgresSaver

from app.graph import build_graph


def make_llm(model: str) -> ChatOllama:
    # reasoning=False skips qwen3's thinking phase, which is very slow on CPU
    return ChatOllama(
        model=model,
        base_url=os.environ.get("OLLAMA_BASE_URL", "http://ollama:11434"),
        reasoning=False,
    )


def main() -> None:
    parser = argparse.ArgumentParser(prog="docker compose run --rm app")
    parser.add_argument("--thread", help="conversation id to continue; a new one is created when omitted")
    parser.add_argument("question", nargs="+")
    args = parser.parse_args()
    question = " ".join(args.question)
    thread_id = args.thread or str(uuid.uuid4())
    with open(os.environ.get("AGENTS_CONFIG", "/app/config/agents.yaml")) as f:
        config = yaml.safe_load(f)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    llms = [make_llm(config[a]["model"]) for a in ("supervisor", "worker", "logs")]
    with PostgresSaver.from_conn_string(os.environ["DATABASE_URL"]) as saver:
        saver.setup()  # creates the checkpoint tables on first use
        graph = build_graph(*llms, checkpointer=saver)
        result = graph.invoke({"question": question}, {"configurable": {"thread_id": thread_id}})
    print(f"[thread {thread_id}]")
    print(f"[supervisor -> {result['next']}]")
    print(result["answer"])


if __name__ == "__main__":
    main()

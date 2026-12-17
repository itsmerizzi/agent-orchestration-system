import logging
import os
import sys

import yaml
from langchain_ollama import ChatOllama

from app.graph import build_graph


def make_llm(model: str) -> ChatOllama:
    # reasoning=False skips qwen3's thinking phase, which is very slow on CPU
    return ChatOllama(
        model=model,
        base_url=os.environ.get("OLLAMA_BASE_URL", "http://ollama:11434"),
        reasoning=False,
    )


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit('usage: docker compose run --rm app "your question"')
    question = " ".join(sys.argv[1:])
    with open(os.environ.get("AGENTS_CONFIG", "/app/config/agents.yaml")) as f:
        config = yaml.safe_load(f)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    graph = build_graph(*(make_llm(config[a]["model"]) for a in ("supervisor", "worker", "logs")))
    result = graph.invoke({"question": question})
    print(f"[supervisor -> {result['next']}]")
    print(result["answer"])


if __name__ == "__main__":
    main()

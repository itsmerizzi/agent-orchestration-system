"""Evaluation: run every case of data/eval_cases.yaml against the real models and print accuracy.

Usage: docker compose run --rm eval
Each case runs in its own thread (`eval-<id>-<random>`); its checkpoints, including a paused one, are deleted afterwards.
"""
import os
import time
import uuid

import yaml
from langgraph.checkpoint.postgres import PostgresSaver

from app import logs, memory
from app.graph import build_graph
from app.main import make_llm

CASES = os.environ.get("EVAL_CASES", "/app/data/eval_cases.yaml")


def run_case(graph, case: dict) -> dict:
    thread_id = f"eval-{case['id']}-{uuid.uuid4().hex[:8]}"
    cfg = {"configurable": {"thread_id": thread_id}}
    start = time.monotonic()
    try:
        graph.invoke({"question": case["question"]}, cfg)
        state = graph.get_state(cfg)
        return {
            "id": case["id"],
            "agent": state.values.get("next"),
            "escalate": any(t.interrupts for t in state.tasks),
            "seconds": time.monotonic() - start,
        }
    except Exception as e:  # one broken case must not hide the others
        return {"id": case["id"], "agent": f"error: {type(e).__name__}", "escalate": None, "seconds": time.monotonic() - start}
    finally:
        graph.checkpointer.delete_thread(thread_id)  # a paused eval run must not show up in `--pending`


def main() -> None:
    logs.setup()
    with open(CASES) as f:
        cases = yaml.safe_load(f)
    with open(os.environ.get("AGENTS_CONFIG", "/app/config/agents.yaml")) as f:
        config = yaml.safe_load(f)
    memory.index_runbooks()  # the runbooks agent searches them
    llms = [make_llm(config[a]["model"]) for a in ("supervisor", "worker", "logs")]
    started = time.monotonic()
    rows = []
    with PostgresSaver.from_conn_string(os.environ["DATABASE_URL"]) as saver:
        saver.setup()
        # memory=None: no recalled incidents, so a case does not depend on earlier demo runs
        graph = build_graph(*llms, checkpointer=saver, runbooks_llm=make_llm(config["runbooks"]["model"]))
        for case in cases:
            got = run_case(graph, case)
            rows.append({**got, "want_agent": case["agent"], "want_escalate": case["escalate"]})
            print(f"done {case['id']} ({got['seconds']:.0f}s)", flush=True)
    total = time.monotonic() - started

    print(f"\n{'case':<30} {'agent want':<10} {'agent got':<10} {'esc want':<9} {'esc got':<8} {'seconds':>7}")
    for r in rows:
        print(f"{r['id']:<30} {r['want_agent']:<10} {r['agent']:<10} {str(r['want_escalate']):<9} {str(r['escalate']):<8} {r['seconds']:>7.1f}")
    delegated = sum(r["agent"] == r["want_agent"] for r in rows)
    escalated = sum(r["escalate"] == r["want_escalate"] for r in rows)
    print(f"\nDelegation accuracy: {delegated}/{len(rows)} ({delegated / len(rows):.0%})")
    print(f"Escalation accuracy: {escalated}/{len(rows)} ({escalated / len(rows):.0%})")
    print(f"Total time: {total:.0f}s")


if __name__ == "__main__":
    main()

# 4. The model of each agent lives in configuration

## Context

Agents have different needs: routing needs a short answer, the logs agent needs reliable tool calling, a general worker needs fluent text. Models improve and change often, and a local machine can only hold one or two of them in memory. Hardcoded model names would force a code change and a rebuild for every experiment.

## Decision

`config/agents.yaml` maps each agent (`supervisor`, `worker`, `logs`, `runbooks`) to a model name. The file is mounted into the containers and read when a run starts, so a change needs no rebuild; the model name appears nowhere else in the code. The code that builds a model takes only that name (`make_llm`), so the provider is also one place to change.

## Consequences

- Swapping one agent's model is a one-line edit plus `ollama pull`; the README shows a measured swap.
- A test with a fake LLM proves each agent receives the model named in its own entry.
- With `OLLAMA_MAX_LOADED_MODELS=1`, a mix of models makes Ollama unload and reload models between agents, which costs seconds per switch on CPU. Mixing pays off only when the smaller model is clearly good enough.
- Only Ollama models are supported today. Another provider would need a small change in `make_llm`.

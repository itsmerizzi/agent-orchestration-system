# 5. PostgreSQL for state, ChromaDB for semantic memory

## Context

The system keeps two different kinds of data. Exact, structured data: alerts, services, logs, run records, and graph checkpoints. And fuzzy data that is searched by meaning: runbooks and past incidents.

## Decision

- PostgreSQL holds the fictional data, the `runs` table and the LangGraph checkpoints (`langgraph-checkpoint-postgres`). The agent tools run parameterized SQL against it.
- ChromaDB holds two collections, `runbooks` and `incidents`, searched by similarity. It uses Chroma's default embedding function (MiniLM, runs in the app container), so no second model has to be loaded in Ollama.

## Consequences

- Each store does what it is good at: transactions and exact queries in PostgreSQL, nearest-neighbor search in ChromaDB. One database for both (for example pgvector) would be fewer services, but it was not needed for this size.
- Two more containers to run and keep in sync; both use named volumes.
- The similarity threshold for recalled incidents was tuned on the demo data only.
- Embeddings are computed on CPU in the app container, which is fine for a few documents but not for a large corpus.

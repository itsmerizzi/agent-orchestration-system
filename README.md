# Agent Orchestration System

A multi-agent system built with Python and LangGraph: a supervisor agent delegates work to specialized worker agents that call tools, keeps persistent memory (PostgreSQL for run state, ChromaDB for long-term semantic memory), runs agent jobs in the background with Redis and Celery, and pauses to escalate to a human when it should not decide alone. Models run locally with Ollama and are configurable per agent. A React UI lets you start runs, watch progress, and answer escalations. Everything runs locally with Docker Compose.

Status: planning

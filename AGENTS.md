# AGENTS.md

Rules for anyone (human or automated) working in this repository.

## Language

- Everything in the repo is written in English: code, identifiers, comments, commit messages, README, PR text.
- The only exception is `docs/plano.md`, which is written in Portuguese for the project owner.

## Running tools

- Never install Python, Node, or any other toolchain on the host.
- Run every tool (Python, pip, pytest, npm, node, linters, etc.) through Docker or Docker Compose.
- No paid cloud resources. LLM inference uses local Ollama only, unless the owner explicitly says otherwise.
- Model names per agent live in configuration (`config/agents.yaml`), never hardcoded in code.

## Shell and file editing

- Never use Bash heredocs (`<<EOF`, `<<'EOF'`, etc.) to create or edit files. Use the file-writing tools instead.

## Attribution

- Never add AI attribution anywhere: no `Co-Authored-By` lines, no "Generated with ..." footers, and no mention of AI tools in commits, PRs, code comments, or docs.
- Commit messages are plain, imperative, and describe the change only.

## Git

- Commit locally on `main` or a branch. Do not create a GitHub repository and do not push unless the owner asks.
- Keep commits small and focused: one stage or one logical change per commit.

## Scope

- Follow the stages in `docs/plano.md`. Do not build ahead of the current stage.
- Keep it simple: no abstractions or options nobody asked for.

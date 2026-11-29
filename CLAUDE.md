# Working rules for Claude Code

`docs/DESIGN.md` is the maintainer's private design doc. It is gitignored: it exists only on the
maintainer's machine and must never be committed. Public docs must not link to or quote it.

- Read `docs/DESIGN.md` (if present) before changing code.
- Work on one milestone only. Propose a short plan and wait for approval before coding.
- Write safety tests with, or before, the code they cover.
- Never delete, skip or weaken any test to make a build pass. If a test seems wrong, explain why
  and get approval before changing it.
- Use only generated dummy files. Never run the app or evaluations against real user folders.
- Keep all file access in the policy module (`src/filedora/policy/`) and all network access in
  the Ollama adapter (`src/filedora/models/`).
- Ask before adding a dependency, widening permissions or departing from the design.
- Report which checks ran, which failed and what was not verified.

## Commands

```sh
uv sync
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```

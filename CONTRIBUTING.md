# Contributing to FileDora

Thanks for your interest! This guide covers setup, checks, style and how pull requests work.
By taking part you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Before you start

- **Discuss large changes in an issue first**, especially anything that touches file access,
  network access, dependencies or the public interfaces (commands, exit codes, JSON output,
  config format).
- Issues labelled `good first issue` are a good place to start.
- **Use only invented data** in issues, tests, examples and screenshots. Never use real files or
  folders from your own machine.

## Setup

You need [uv](https://docs.astral.sh/uv/) and Git. uv installs a suitable Python if needed.

```sh
git clone https://github.com/jomajoka/filedora.git
cd filedora
uv sync          # creates .venv with locked dependencies
uv run filedora --help
```

## Checks

Run all of these before opening a pull request. CI runs the same checks on Windows and Linux.

FileDora supports Windows and Linux. On macOS, many tests fail because the folder policy refuses
unsupported systems; rely on CI, or use a Linux virtual machine or container.

Some tests need to create symbolic links. On Windows that requires Developer Mode (Settings →
System → For developers); without it those tests are skipped locally. CI never skips them.

```sh
uv run ruff check .          # lint
uv run ruff format --check . # formatting (run without --check to fix)
uv run mypy                  # type check (strict)
uv run pytest                # tests
```

CI never uses Ollama or a real model. Tests use a scripted fake model and generated dummy files.

## Code style

- Python 3.12+, fully type-annotated; mypy runs in strict mode.
- Ruff handles formatting and linting; line length is 100.
- Keep the layers separate: the CLI calls the engine, and the engine never imports the CLI or
  prints anything.
- All file access goes through `src/filedora/policy/`. All network access goes through
  `src/filedora/models/`.

## Safety rules

- Write safety tests with, or before, the code they cover.
- **Never delete, skip or weaken any test** to make a build pass, and especially not a safety
  test. If you think a test is wrong, explain why in the pull request or open an issue.
- The **Security test guard** check fails when a pull request removes, renames or newly skips a
  test in `tests/security/`, or changes a `conftest.py` there. Adding tests, including new
  platform-specific ones, is always fine. If your change really needs it, explain why in the
  pull request description: the maintainer reviews it and, if they agree, adds the
  `security-tests-approved` label. You don't need to do anything else.
- New dependencies need approval in an issue first. Say what they do and what license they use.

## Pull requests

1. Create a short-lived branch from `main`.
2. Give the pull request title a [Conventional Commits](https://www.conventionalcommits.org/) prefix:
   `feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:` or `ci:`.
3. Include tests, update any affected docs, and add a `CHANGELOG.md` entry under **Unreleased**
   for user-visible changes.
4. Fill in the pull request template, including how you tested it.
5. Pull requests are squash-merged once checks pass and a maintainer has reviewed them.

## Worked example: adding an evaluation task

*The evaluation runner arrives in a later milestone; this section shows the planned format and
will be updated when it lands.*

Evaluation tasks live in `evals/tasks/` as JSON. Each task has a question, a fixed "now" date, the
files that must be returned and any other files that are acceptable:

```json
{"id": "date-01", "split": "dev", "question": "Find the internship notes I edited last month",
 "now": "2026-11-29T12:00:00+05:30", "required": ["Notes/internship.md"], "acceptable": []}
```

To add one:

1. Pick a new `id` (category plus number) and use `"split": "dev"`. Don't add tasks to the
   held-out split, and don't tune the agent against it.
2. If your task needs new dummy files, add them to the generator in `evals/generate.py`,
   including their modified times. Git doesn't keep file times, so they must be set by the generator.
3. Run the evaluation and check that your task behaves as you expect.
4. Open a pull request with `test:` or `feat:` in the title.

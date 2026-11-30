# FileDora

> **Status: early development (pre-release).** `folders` and `search` work; `ask` and `doctor`
> are not implemented yet. Follow progress in [CHANGELOG.md](CHANGELOG.md).

FileDora is a command-line agent that finds files for you. You ask in plain language, for example
*"find the internship notes I edited last month"*, and a model running **locally** through
[Ollama](https://ollama.com) searches the folders you have approved.

## Design principles

- **Read-only.** FileDora has no tools that change, move or delete files, and no shell access.
- **Only folders you approve.** Permissions are enforced in code, whatever the model asks for.
- **Local only.** It talks to an Ollama server on your own machine and refuses cloud models.
  It sends no telemetry.
- **No made-up results.** Every path, date and snippet comes from real file-system results,
  never from model-written text.
- **Measured.** Its quality is evaluated against a plain keyword search, and the results will be
  published, failures included.

## Requirements

- Python 3.12 or newer
- Windows or Linux. **macOS is not supported yet:** FileDora's safety checks are only written
  for Windows and Linux, so on other systems it refuses to approve folders or search.
- Ollama with a tool-calling model, for `filedora ask` (the default model is not chosen yet)

## Quickstart

FileDora is not on PyPI yet. To try the development version:

```sh
git clone https://github.com/jomajoka/filedora.git
cd filedora
uv sync
uv run filedora --help
```

## Try it out

Make a folder of invented files and search it. Don't point FileDora at your real folders just to
try it.

```sh
uv run python scripts/make_demo_folder.py ./filedora-demo --today 2026-11-30
uv run filedora folders add ./filedora-demo
uv run filedora search lentils
```

`--today` is optional. It fixes the files' dates, so your output matches this:

```text
1 file matched: lentils

.../filedora-demo/Recipes/dal.md
  modified 2026-11-01 12:00, matched in text
  2: Simmer lentils, then stir in toasted cumin.

Skipped by safety rules: 2 files (denied 1, hidden 1).
```

The demo folder also contains a hidden draft and a `.env` file. FileDora skips both. When you're
done, run `uv run filedora folders remove ./filedora-demo`.

## Commands

| Command | What it does |
| --- | --- |
| `filedora folders add PATH` | Approve a folder for searching |
| `filedora folders list` | Show approved folders |
| `filedora folders remove PATH` | Revoke a folder |
| `filedora search QUERY [--json]` | Plain keyword search, no model |
| `filedora ask QUESTION` | Ask the agent (not implemented yet) |
| `filedora doctor` | Check config, folders, Ollama and the model (not implemented yet) |

## What v1 will not do

PDF, Word or OCR; semantic search or a persistent index; follow-up questions; changing or opening
files; cloud models; plugins; a graphical app. See [SECURITY.md](SECURITY.md) for known limits.

## Evaluation

Not run yet. Method and results will be in [docs/EVALUATION.md](docs/EVALUATION.md).

## Contributing

Contributions are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md), and please follow the
[Code of Conduct](CODE_OF_CONDUCT.md). For questions, see [SUPPORT.md](SUPPORT.md).

## License

[Apache License 2.0](LICENSE). Copyright 2026 jomajoka.

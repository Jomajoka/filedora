# FileDora

> **Status: early development (pre-release).** All commands work, but no default model has been
> chosen yet. Follow progress in [CHANGELOG.md](CHANGELOG.md).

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

The demo folder also contains two PDFs, a hidden draft and a `.env` file. FileDora searches the
text inside the PDFs and skips the other two:

```sh
uv run filedora search placement
```

```text
1 file matched: placement

.../filedora-demo/Letters/offer-letter.pdf
  modified 2026-11-01 12:00, matched in text
  2: We are pleased to confirm your placement as a paper lantern apprentice.

Skipped by safety rules: 2 files (denied 1, hidden 1).
```

The offer letter never uses the word "internship", so `filedora search internship` finds only
`Notes/internship.md`. Bridging different wording like this is what `filedora ask` is for.

Searches understand dates such as `yesterday`, `last week`, `in march`, `3 days ago` or
`since june`, counted from today's date, and forgive small spelling mistakes in them
(`yesterdy`, `last weak`). Files modified in those dates come first, files outside them are
marked, and the dates understood are shown, for example `Dates: 2026-10-01 to 2026-10-31 (last
month)`. If no file has any of the other words, the files modified in those dates are listed.
To try it, make a demo folder without `--today`, so its files are dated around today, then run
`uv run filedora search packing this month`.

Searches match whole words, ignoring case and plural endings: `invoice` finds "Invoices", but
`car` doesn't find "carrot". Words in file names are split at dashes, underscores, capital
letters and digits, so `tax return` finds `TaxReturn2025.txt`. Words such as `pdf`, `photos` or
`notes` put files of that kind first. Results are ranked so that rare words count more than
common ones ("basil" more than "file"), a word in a file's name counts more than a mention in
its text, and files matching more of your words come first. In Chinese, Japanese, Thai and other languages written
without spaces between words, a search word matches anywhere in the text.

When you're done, run `uv run filedora folders remove ./filedora-demo`.

### Asking the model

`filedora ask` needs [Ollama](https://ollama.com) running on this computer and an installed model
that supports tool calling. Choose it once; FileDora checks that it is installed, runs locally
(not an Ollama cloud model) and supports tool calling before saving it:

```sh
ollama pull MODEL
uv run filedora model set MODEL
uv run filedora ask "where is my dal recipe?"
```

`--model NAME` uses another model for one question without saving it. `--verbose` prints each
step on stderr (tool names, argument counts, statuses and timings, never file contents, search
terms or paths). `--json` prints the result as JSON (`schema_version` 1).

`ask` exits with 0 when it answered (including when nothing matched), 2 for a usage or config
problem (such as no approved folders or no model set), 3 when Ollama or the model is unavailable
or refused, and 4 when the model stopped at a limit or did not give a valid answer.

### Checking your setup

`filedora doctor` checks everything `ask` needs and reports each check on its own line, marked
`ok`, `warn`, `fail` or `skip` (not checked because something it needs failed first):

- the config file, and whether a model is set
- each approved folder (it must still exist and pass the safety rules; no file in it is opened)
- Ollama: the address and whether it answers
- the model: installed, runs on this computer and supports tool calling
- whether Ollama's cloud features are turned off

The last check is advice only. FileDora refuses cloud models either way, and Ollama doesn't
document how it reports this setting. If the cloud features are on, `doctor` warns and explains
how to turn them off.

`doctor` changes nothing and sends Ollama no question or folder path. It exits with 0 when
nothing failed (warnings are fine), 2 when the config, the model setting or a folder failed, and
3 when Ollama or the model failed.

## Commands

| Command | What it does |
| --- | --- |
| `filedora folders add PATH` | Approve a folder for searching |
| `filedora folders list [--json]` | Show approved folders |
| `filedora folders remove PATH` | Revoke a folder |
| `filedora search QUERY [--json]` | Plain keyword search of file names and of the text in `.txt`, `.md` and `.pdf` files, with dates such as "last month" understood; no model |
| `filedora model set NAME` | Choose the Ollama model (checked before it is saved) |
| `filedora ask QUESTION [--json] [--verbose] [--model NAME]` | Ask the local model to find files |
| `filedora doctor` | Check config, folders, Ollama and the model |

`--json` output carries a `schema_version`. New fields can be added without changing it, so
programs reading it should ignore fields they don't know. Removing or renaming a field, or
changing its type or meaning, comes with a new `schema_version`.

## Search index

An optional [local search index](docs/decisions/0007-persistent-search-index.md) is planned.
Current searches keep word counts in memory only for the duration of a run.

## What v1 will not do

Word documents, or scanned PDFs (OCR: only PDFs with real text are searched); semantic search;
follow-up questions; changing or opening files; cloud models; plugins; a graphical app.
See [SECURITY.md](SECURITY.md) for known limits.

## Evaluation

The keyword-search baseline (no model) is in [docs/EVALUATION.md](docs/EVALUATION.md), with
how to run it. Model results come later.

## Contributing

Contributions are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md), and please follow the
[Code of Conduct](CODE_OF_CONDUCT.md). For questions, see [SUPPORT.md](SUPPORT.md).

## License

[Apache License 2.0](LICENSE). Copyright 2026 jomajoka.

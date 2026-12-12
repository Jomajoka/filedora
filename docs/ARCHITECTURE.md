# Architecture

FileDora places an **engine** between the model and your files, so every request the model makes
is checked in code before anything is read.

```mermaid
flowchart LR
    user([You]) --> cli

    subgraph app [FileDora process]
        cli["CLI<br/>parse input, render results,<br/>strip control characters"]
        engine["Engine<br/>agent loop, limits, prompts,<br/>file ID map, tracing"]
        tools["File tools<br/>search_files, search_text,<br/>read_file"]
        policy["File policy<br/>approved folders, path checks,<br/>deny list, size limits"]
        adapter["Model adapter<br/>loopback-only HTTP,<br/>no redirects or proxies"]
        config[("Config (TOML)<br/>settings only")]
    end

    cli --> engine
    cli -- "search: no model" --> tools
    cli --> config
    engine --> tools
    tools --> policy
    policy --> files[("Approved folders")]
    engine <--> adapter
    adapter <--> ollama["Ollama on 127.0.0.1"]

    classDef untrusted stroke-dasharray: 5 5
    class ollama,files untrusted
```

Dashed boxes are **untrusted inputs**: the model's replies, file names and file contents.

## Modules

| Module | Responsibility |
| --- | --- |
| `cli/` | Parses commands and displays structured results from the engine. Strips terminal escape and control characters. The only layer that prints. |
| `engine/` | Runs the agent loop, owns the limits (`limits.py`), builds prompts, creates each run's tool context and emits trace events. Returns typed results; never prints or prompts. |
| `models/` | The `ModelClient` interface, a scripted fake for tests, and the Ollama adapter. **All network access lives here.** |
| `tools/` | The tools the model can call, their argument schemas, and the keyword-search baseline. Each run's `ToolContext` holds the file policy, the clock, the limits and the map from file IDs to files; tools receive limits from it and never import `engine/`. |
| `policy/` | Approved folders, access checks and the deny list. **All access to user files goes through here.** |
| `documents/` | PDF text extraction. The file policy reads a PDF's bytes; `PdfExtractor` sends only those bytes to a separate worker process (`python -I -m filedora.documents.worker`), which never gets a path and opens no files. Time, size and memory limits stop a malformed or hostile PDF from hanging, flooding or crashing FileDora. |
| `config.py`, `types.py`, `clock.py` | Config loading, shared typed records, and an injectable clock so tests are repeatable. |

Dependencies point inward: the CLI calls the engine, and the engine never imports the CLI. That
lets a future graphical app reuse the engine.

## Data flow for `filedora ask`

1. The CLI loads the config and passes the question to the engine.
2. The engine sends the model the system prompt, the current date and timezone, the question and
   the tool schemas.
3. The model replies with exactly one tool call. The engine validates it; unknown tools, unknown
   arguments and repeated identical calls are rejected.
4. The tool runs through the file policy and returns a bounded, structured result as a tool message,
   marked as data.
5. This repeats until the model calls `finish` with a list of file IDs, or a limit is reached.
6. The engine builds the results from its own records for those IDs. The model never supplies a
   path, a date or a snippet.

### How a run ends

The loop is `engine/agent.py`; `engine/service.py` connects it to the Ollama adapter
(`models/ollama.py`) for `filedora ask`. Before any request is sent, the engine checks the
question, the config, the approved folders, the model name, the platform and the Ollama address;
then Ollama must confirm that the model is installed, runs locally and supports tool calling.

| Status | When |
| --- | --- |
| `ok` | The model called `finish` with one or more file IDs |
| `no_matches` | The model called `finish` with an empty list |
| `step_limit` | 6 model requests were made without a valid `finish` |
| `timeout` | The run took 300 seconds, or one model request timed out |
| `invalid_model_output` | A third invalid reply, after both repair attempts were used |
| `model_error` | The model could not be reached or did not answer usably |

Only `ok` returns results. A run that stops at a limit returns none, even if earlier searches
found files.

**Invalid replies** use one of 2 repair attempts: the model gets a short error and tries again.
These are plain text with no tool call, more than one tool call, an unknown tool, arguments that
aren't a valid JSON object, unknown or wrongly typed arguments, and a `finish` that names an ID
no search in this run returned. Error messages never repeat the model's arguments.

**Other refusals** don't use a repair: an identical repeated call (the model is told to change it
or finish), and a tool error such as reading an unknown file ID.

Every model request counts toward the 6, repairs included. Each request may take up to 120
seconds in total, but never longer than the time left in the run. File IDs are valid for one run only.

The result also reports whether any search was incomplete (`search_truncated`, `files_missed`,
`folders_unavailable`) and the skip counts by reason. Each count is the largest seen in any one
search rather than a total.

**One scan per run:** all searches in one run (one question, or one `filedora search`) share a
single scan of the approved folders, made by the first search. The text of each file read
through the policy, or the reason it was skipped, is kept in memory for the rest of the run, so
later searches and `read_file` don't read the file again. The text is never written to disk, a
trace or verbose output, is capped at 64 MiB per run (files past the cap are read again when
needed) and is dropped when the run ends. Files added or changed during a run are seen by the
next run.

**Reading ahead on two threads:** a search reads text files through the policy on 2 threads, a
few files ahead of where it is (`ToolContext.read_texts`), because a first open can wait on the
disk or on antivirus scanning. Every read goes through the same policy checks. The cache, skip
reasons and PDFs stay on the search's own thread, in scan order, so results are the same as
reading one file at a time. When the search stops (done, or past its deadline), reads not yet
started are cancelled and running ones finish before it returns: no file is read after a
search ends. The thread count is kept low (`READ_THREADS` in `engine/limits.py`) so a search
does not load the computer.

**Tracing:** the engine emits one event per model request, with the step number, the tool name,
the number of arguments, a status and the duration. Events have no free text fields, so they can
never hold search terms, paths, file text or anything the model wrote.

### The search flow: code searches, the model picks

`engine/flow.py` answers a question with a fixed flow instead of the open-ended loop
([decision 0006](decisions/0006-code-searches-model-picks.md)). It is not yet used by
`filedora ask`.

1. The keyword search with the question's words starts at once. Meanwhile, on another thread, one
   model call (`suggest_words`) is sent only the system prompt and the question, and returns
   other words and, optionally, a date range and file types.
2. Code searches again with the question's words and the model's. Files that fit the suggested
   dates and types move to the front; none is dropped. The top 8 become candidates, shown with
   their IDs, folder-relative paths, dates and snippets.
3. The model calls `finish` with candidate IDs, or `search_again` once with new words.

The first call is optional: if it fails, times out or is invalid, the flow goes on with the
keyword results, without a repair. The choosing step follows the loop's rules above: 2 repair
attempts, only IDs the model was shown, results from the engine's records, and the same statuses.
The 6-request limit counts the first call. Each step offers the model only its own tools.

`filedora search` skips the model. It runs the keyword baseline (`tools/baseline.py`) through the
same file policy and ranks files with BM25: rare words count more than common ones, repeats
count less and less, long texts are held back, a word in the file name counts as much as many
in the text, and the score is scaled by the share of query words a file matches. Equal scores
go newest first.

**Dates are worked out by code, not by a model.** `tools/dates.py` finds date phrases in the
query ("yesterday", "last week", "in march", "3 days ago", "since june") and turns them into an
exact date range from today's date, so the same words always mean the same dates. It is pure
code: no files, no network. Spelling mistakes in date words are corrected from a fixed list of
date words only, within one or two letters and with the same first letter, and only in a phrase
with at least one correctly spelled word. Months, weekdays and years count only next to a word
such as "in", "last" or a day number, because "may", "march" and "2025" are often ordinary words
or parts of names. The date words leave the search words, except months and years, which often
appear in file names. Files modified in the range come first and none is dropped; if no file has
any of the words, the files modified in the range are listed instead.

A search is reported as **incomplete** when it may have missed files: results over the limit, the
scan or time limit, files that could not be read (too large, not text, changed, unreadable), or
approved folders that could not be searched. Files skipped on purpose by the safety rules (hidden,
denied names, links, hard links) are listed separately and don't make a search incomplete. The
JSON output always includes every skip count.

## `filedora doctor`

`engine/service.py` `diagnose()` returns one typed `Check` (area, status, message) per check, and
`cli/doctor_output.py` prints them and picks the exit code. Every check runs even when an earlier
one fails, with two exceptions: a config that can't be read stops everything, and the model and
cloud checks need Ollama to answer (they are reported as `skip` otherwise).

Folders are checked with the same `FilePolicy` that searches use, but nothing is scanned or read.
Ollama gets only metadata requests: `/api/version`, `/api/tags` and `/api/show` (the same
local-only checks as `ask`), and `/api/status` for the cloud setting. That endpoint is
undocumented, so its answer can only produce a warning; a missing or unexpected reply means
"unknown", never a failure.

## Trust boundaries

| Boundary | What crosses it | Protection |
| --- | --- | --- |
| Model → engine | Tool calls, `finish`, notes | Schema validation, one call per turn, limits, unknown IDs rejected, notes length-capped and labelled as model-written |
| Engine → files | Search and read requests | File policy: approved roots, real-path component checks, no links, revalidation on open, size limits |
| PDF bytes → PDF worker | The content of one PDF at a time | Separate process in Python's isolated mode, bytes only (no path), 20 MiB per PDF, 5 s per PDF and 30 s of PDF time per question, 1 MiB of text per PDF, 512 MiB of memory on Linux; output discarded except length-checked replies; a failed PDF is skipped with a reason |
| Files → model | Names, snippets, text | Bounded output, marked as data; paths shown relative to their approved folder (for example `Notes/Recipes/dal.md`); errors never reveal anything outside approved folders |
| Engine → terminal | Paths, snippets, notes, errors | Control and escape characters stripped |
| App → network | Model requests | Literal loopback IP and port only (no host names, not even `localhost`), checked before connecting; redirects and proxies disabled; replies size-capped; a model is used only if Ollama lists it as installed, nothing marks it as remote (cloud), and it supports tool calling |

## What FileDora skips and why

FileDora reports each skipped item in text output and in JSON `skipped_counts`. The reasons below
come directly from `SkipReason`.

| Reason (as shown in output) | What it means | Example | Why it's skipped |
| --- | --- | --- | --- |
| `hidden` | The name starts with a dot, or Windows marks the item hidden or system. | `Notes/.private-draft.md` | Hidden items commonly contain configuration or data the user did not intend to search. |
| `denied` | The file or folder name matches the case-insensitive secret denylist. | `Project/credentials.json` | Credential files, private keys and secret-store folders must never reach search results or the model. |
| `link` | The item is a symbolic link, Windows junction, or other reparse point. | `Notes/archive-link` | Following links could escape an approved folder or reach an unexpected target. |
| `hard_link` | A regular file has more than one hard link. | `Notes/shared-copy.txt` | A hard link can make a file from outside the approved folder, or a denied file, appear inside it under a harmless name. |
| `invalid_name` | On Windows, the name contains `:` or is a reserved device name. On any platform, the name is not valid Unicode (invalid bytes on Linux, an unpaired surrogate on Windows). | `Notes/CON.txt` | Windows device and alternate-stream names do not behave like ordinary files. A name that is not valid Unicode cannot be printed or sent to the model. |
| `not_regular` | The item is neither a regular file nor a directory. | `Notes/import-pipe` | Devices, sockets and Linux FIFOs can block, stream unbounded data, or have side effects. |
| `unreadable` | Metadata or contents could not be opened safely, including a permission error. | `Notes/private.txt` | FileDora does not bypass operating-system permissions or guess at partial data. |
| `too_large` | The file is larger than the fixed 1 MiB limit (20 MiB for PDFs), checked from its listed size and again while reading, or a PDF has more than 1 MiB of text. | `Notes/export.txt` | Bounded reads prevent excessive memory use and oversized model input. |
| `not_text` | A `.txt` or `.md` file contains a NUL byte or is not valid UTF-8 text. | `Notes/photo.bin` | FileDora v1 searches UTF-8 text and PDF text only, and does not interpret other binary data. |
| `encrypted` | A PDF needs a password, or uses encryption FileDora cannot open (AES). | `Bank/statement.pdf` | FileDora never asks for or guesses passwords. |
| `no_text` | A PDF has no text, such as scanned pages. | `Scans/receipt.pdf` | Reading text from images (OCR) is not part of v1. |
| `parse_failed` | A PDF could not be parsed: it is malformed, or the PDF worker failed. | `Downloads/broken.pdf` | A malformed file is skipped rather than guessed at. |
| `time_limit` | A PDF took more than 5 s, or the question had already spent 30 s on PDFs. | `Reports/huge-scan.pdf` | Time limits stop one hostile or very complex PDF from stalling the search. |
| `changed` | A file or parent folder moved, disappeared, or changed identity after it was checked. | `Notes/today.txt` | Revalidation prevents time-of-check/time-of-use swaps from redirecting a read. |
| `outside_root` | A path or approved folder recorded during the search is not strictly inside a currently approved folder. This is a defensive check and should not appear in normal use; please report it if you see it. | `Notes/../other-notes.txt` | Approved-folder boundaries are enforced in code, even if an internal entry is malformed. |

`hidden`, `denied`, `link`, `hard_link`, `invalid_name`, `not_regular` and `outside_root` are
**safety skips** and appear on the "Skipped by safety rules" line. `unreadable`, `too_large`,
`not_text`, `changed`, `encrypted`, `no_text`, `parse_failed` and `time_limit` mean a potentially
searchable file was missed, so they make the search **incomplete**.

A skipped folder counts once and nothing inside it is examined, so one hidden folder can account for
many files. Each item gets one reason, and the first matching rule wins: for example, `.env` and
`.ssh` are reported as `denied`, not `hidden`.

Platform details: Windows hidden/system attributes and reserved device names produce `hidden` and
`invalid_name`; Windows junctions/reparse points produce `link`. Linux FIFOs, sockets and devices
produce `not_regular`. The dot-name rule, denylist, link checks, hard-link checks and read-time
limits apply on both supported platforms.

See [SECURITY.md](../SECURITY.md) for the threat model and known limits.

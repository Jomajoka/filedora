# Changelog

All notable user-visible changes to FileDora are recorded here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/). Before 1.0, breaking changes raise the minor version
and are always listed.

## [Unreleased]

### Added

- `filedora search` understands dates such as "yesterday", "last week", "in march", "3 days
  ago" and "since june", including small spelling mistakes ("yesterdy", "last weak"). Files
  modified in those dates come first, others are marked "outside the dates", and the dates
  understood are shown. A question with only dates ("yesterday") lists the files modified then.
  The JSON output has a new `dates` field (`from`, `to`, `phrases`, or `null`).
- PDF text is searched and read: `filedora search`, and the model's `search_text` and
  `read_file`, cover `.pdf` files as well as `.txt` and `.md`. PDFs are parsed with `pypdf` in a
  separate worker process that receives only the file's bytes, with limits of 20 MiB and 5 s per
  PDF, 1 MiB of text, and 30 s for all PDFs in a question. Skipped PDFs are reported as
  `encrypted`, `no_text` (such as scanned pages), `parse_failed`, `time_limit` or `too_large`.
- `filedora doctor`: checks the config, each approved folder, Ollama, the model and Ollama's
  cloud setting, and prints one line per check (`ok`, `warn`, `fail` or `skip`). It changes
  nothing, opens no file in the folders and sends Ollama no question. Exit codes: 0 nothing
  failed (warnings allowed), 2 config, model setting or folder problem, 3 Ollama or the model
  unavailable or refused.
- `filedora ask QUESTION`: a model running locally in Ollama searches the approved folders and
  lists the files it chose, with the same paths, dates and snippets as `filedora search`. Its
  note, if any, is labelled as written by the model. `--json` output is versioned
  (`schema_version` 1), `--verbose` prints each step on stderr without file contents, search
  terms or paths, and `--model NAME` uses another model for one question without saving it.
  Exit codes: 0 answered (including no matches), 2 usage or config error, 3 Ollama or the model
  unavailable or refused, 4 the model stopped at a limit or gave no valid answer.
- `filedora model set NAME`: saves the model to use, only after Ollama confirms it is installed,
  runs on this computer (not a cloud model) and supports tool calling.
- Generate an invented, dated sample folder with
  `uv run python scripts/make_demo_folder.py PATH [--today YYYY-MM-DD]`, printing the created
  file count and next command on success. It includes two text PDFs: an offer letter worded
  differently from the internship note, and a ferry booking.
- `filedora search QUERY [--json]`: keyword search of the approved folders, with no model. It
  ranks files by how many query words their name or text contains and shows matching lines. It
  says when a search was incomplete (a limit was reached, files could not be read, or a folder
  could not be searched) and how many files the safety rules skipped. `--json` output is
  versioned (`schema_version` 1). It exits with 0 even when nothing matches, and 2 when no
  folders are approved or the query has no search words.
- Deterministic text-search snippets with case-insensitive matching, preserved line numbers and
  bounded previews for long matching lines.
- `filedora folders list --json` prints the approved folders as JSON (`schema_version` 1).
- `filedora folders add`, `list` and `remove`. Folders are checked before approval: drive and
  filesystem roots, the home folder (or anything containing it), network paths, system folders,
  and folders that are links or junctions are refused.
- Config file (`config.toml`) in the per-user config folder. `FILEDORA_CONFIG_DIR` overrides
  its location.
- Project skeleton: `filedora` command with `--version` and stub subcommands
  (`folders add|list|remove`, `search`, `ask`, `doctor`).
- Continuous integration on Windows and Linux.
- Community and security documentation.

### Changed

- Searches are faster: text is split into words about 3 times faster, and text files are read
  on 2 threads, a few files ahead. On 5,000 generated files a first search of files never
  opened before took 26 s instead of 57 s, and a repeat search 3.8 s instead of 5.5 s. Every
  read still goes through the same safety checks, results are unchanged, and no file is read
  after a search ends.
- `filedora search` ranks results with BM25 instead of counting matched words: rare words
  count more than common ones, repeats count less and less, long files are held back, a word in
  the file name counts as much as many in the text, and files matching more of the words rank
  higher. Equal scores still go newest first. The model in `filedora ask` sees its candidates
  in this order.
- `filedora search` matches whole words instead of parts of words, ignoring case and plural
  endings: "car" no longer finds "carrot", and "invoice" finds "Invoices". File names are split
  into words at dashes, underscores, capital letters and digits ("tax return" finds
  `TaxReturn2025.txt`). Words such as "pdf", "photos" or "notes" put files of that kind first,
  without dropping others. Languages written without spaces between words (such as Chinese,
  Japanese and Thai) still match parts of words. Phrases the model suggests in `filedora ask`
  match when the file has all of their words.
- Searches for one question now share a single scan of the approved folders and read each file
  at most once. The text is kept in memory only (up to 64 MiB) and dropped when the question
  ends. Repeated searches in a question are much faster; files added during a question are
  seen by the next question.
- FileDora now refuses to approve folders or search on operating systems other than Windows and
  Linux, including macOS, because its safety checks are not implemented there.

### Fixed

- The time limit on each request to Ollama now covers the whole request. Before, it applied to
  each read, so a reply that kept arriving slowly could run far past the limit.
- `filedora ask` no longer prints an empty "matched in" for a file found only by its name,
  type or date filters.

### Security

- Reject reserved Windows device names with spaces before the extension, such as `CON .txt`.

- Text shown on screen now also escapes invisible characters (zero-width characters, the soft
  hyphen, the byte order mark), line and paragraph separators, and the stand-in characters Python
  uses for file names with invalid bytes. Such a name could hide text or crash the output.
- File and folder names that are not valid Unicode (invalid bytes on Linux, an unpaired surrogate
  on Windows) are now skipped and counted as `invalid_name`. Before, one such name could crash
  `search` or `ask`.
- Text that cannot be encoded as UTF-8 (lone surrogates) in Ollama's replies, or in a question
  typed with invalid bytes on Linux, is replaced with U+FFFD before it is used or sent. Before,
  it crashed `ask`.
- `filedora folders add` now refuses a folder whose path is not valid Unicode, as typed or once
  resolved, and leaves the config unchanged. Before, it crashed while saving the config.
- Text shown on screen now also escapes Unicode tag characters (U+E0000 to U+E007F), which are
  invisible and can spell out hidden text. Escapes above U+FFFF use eight digits, such as
  `\U000e0041`.
- Text shown on screen now escapes every invisible format character, control character and
  line or paragraph separator, chosen by Unicode category instead of a fixed list, so
  characters added in later Unicode versions are covered too. This adds, for example, the
  Arabic number signs (U+0600 to U+0605) and U+206A to U+206F. Spaces are kept. Joined emoji
  now show the zero-width joiner between their parts as `\u200d`.

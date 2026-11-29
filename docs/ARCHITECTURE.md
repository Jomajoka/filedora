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

`filedora search` skips the model. It runs the keyword baseline (`tools/baseline.py`) through the
same file policy, ranks files by how many distinct query words they contain, and doesn't interpret
dates.

A search is reported as **incomplete** when it may have missed files: results over the limit, the
scan or time limit, files that could not be read (too large, not text, changed, unreadable), or
approved folders that could not be searched. Files skipped on purpose by the safety rules (hidden,
denied names, links, hard links) are listed separately and don't make a search incomplete. The
JSON output always includes every skip count.

## Trust boundaries

| Boundary | What crosses it | Protection |
| --- | --- | --- |
| Model → engine | Tool calls, `finish`, notes | Schema validation, one call per turn, limits, unknown IDs rejected, notes length-capped and labelled as model-written |
| Engine → files | Search and read requests | File policy: approved roots, real-path component checks, no links, revalidation on open, size limits |
| Files → model | Names, snippets, text | Bounded output, marked as data; errors never reveal anything outside approved folders |
| Engine → terminal | Paths, snippets, notes, errors | Control and escape characters stripped |
| App → network | Model requests | Loopback address only; redirects and proxies disabled; cloud models refused |

See [SECURITY.md](../SECURITY.md) for the threat model and known limits.

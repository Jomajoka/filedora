# Changelog

All notable user-visible changes to FileDora are recorded here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/). Before 1.0, breaking changes raise the minor version
and are always listed.

## [Unreleased]

### Added

- Generate an invented, dated sample folder with
  `uv run python scripts/make_demo_folder.py PATH [--today YYYY-MM-DD]`. On success the script
  prints how many files it created and the `filedora folders add` command to try next.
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

- FileDora now refuses to approve folders or search on operating systems other than Windows and
  Linux, including macOS, because its safety checks are not implemented there.

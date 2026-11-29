# Changelog

All notable user-visible changes to FileDora are recorded here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/). Before 1.0, breaking changes raise the minor version
and are always listed.

## [Unreleased]

### Added

- Deterministic text-search snippets with case-insensitive matching, preserved line numbers and
  bounded previews for long matching lines.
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

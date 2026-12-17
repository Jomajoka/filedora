# 0007. A local index for keyword search

Date: 2026-12-17 · Status: accepted

## Context

FileDora keeps text and word counts for one question. The next invocation reads and splits
the same files again. In the [search benchmark](../EVALUATION.md), searching 10,000 files
with two readers took 7.0 seconds with a warm operating system cache and 0.62 seconds with
the previous search's data still in memory. A persistent index could save repeated work,
but it also leaves sensitive information on disk and can fall behind the files.

## Decision

Add an optional, per-user SQLite index for keyword search. Keep the current search available
without an index. Explain what is stored before the user enables indexing. Refresh it during
searches, with no background service. The first implementation targets `filedora search`.

### What stays on disk

Use Python's `sqlite3` and ordinary tables. Store the approved root's identity, relative
path, file identity (device and inode), byte size, modification time in nanoseconds, document
length and frequency of each normalized word form. Version the schema and the rules for
extraction, matching and file eligibility. Rebuild incompatible data.

Do not save source text, snippets, word positions, questions or model replies. **Paths and
individual words can still reveal secrets.** Keep the database and its temporary files in
a private directory under local application data on Windows or the user's local cache on
Linux. Keep it outside searchable folders and out of roaming or synced storage. If the
location is unsuitable, fall back to ordinary search. FileDora never uploads the index.
Users who sync or back up these directories should leave indexing off.

### How a search uses the index

1. Start with a fresh scan through `FilePolicy`. Only files in this scan can participate.
   Use current names, dates and types. Never open a path supplied by the database.
2. Before using stored counts, have the policy check current read access, folder chain,
   file identity, links and limits. Reuse counts only if the root, path, identity, size
   and modification time still agree. Read new or changed files through the policy and
   replace their counts in a transaction. Discard stale counts on a failed read.
3. Compute BM25 over the eligible documents for this search, including those with no
   matching words. Preserve filename matches, date fallback, tie breaking and skip counts.
   Use ordinary search for substring queries that word counts cannot answer.
4. Re-read shortlisted files through the policy before returning content matches or
   snippets. Verify the match against current text. On disagreement, invalidate the entry
   and repeat the search without the index within the original deadline. Preserve the
   existing rules for name-only results and incomplete searches.

### Removal and recovery

- Purge deleted or newly excluded files after a complete scan. An interrupted scan cannot
  establish deletion. Unseen entries never contribute to that search.
- Purge a folder's records when approval is revoked. Coordinate writes with revocation so
  an older search cannot restore removed records. If cleanup fails, report it, keep the
  revocation in effect and disable index reuse until cleanup succeeds.
- Provide `filedora index clear` to remove the database and its side files without touching
  approved files. Report index status and disk usage in `filedora doctor`. Clearing the
  index cannot guarantee secure erasure from storage or backups.
- Enforce a disk budget. If the index is full, locked, corrupt or unavailable, continue
  with ordinary search. Rebuild corrupt data from approved files only. A partial index
  must never silently narrow a search.

## Consequences

The first search pays the cost of building the index. Later searches still scan directories
and check permissions. A change that preserves identity, size and modification time can
escape detection, especially when it introduces a new match. Rechecking candidates cannot
find every such omission. Clearing the index forces a fresh read.

We considered a contentless FTS5 table with `detail=none`. It would identify candidates
but would omit the per-document term frequencies our ranker needs. Ordinary tables let
us keep FileDora's word splitting and scoring rules. Storing full text would speed up
snippet generation at the cost of retaining a second copy of private documents.

Before enabling indexed search, compare results and skip counts against ordinary search
on generated files. Test permission changes, link swaps, replacement, deletion, revocation
during refresh, interrupted updates, corruption and disk limits. Measure initial build time,
repeat searches, refresh after edits and disk use separately.

# Evaluation

*The keyword-search baseline has run on the development tasks. Model runs and the held-out
tasks come later.*

## Method

- 30 tasks over generated dummy files: 20 for development and 10 held out from tuning.
  The held-out tasks are public, but the agent is not tuned against them.
- Tasks cover file names, content, date phrases, combined filters, multi-step searches,
  near-duplicates, requests with no matches, and instructions injected into files.
- Each model task runs 3 times.
- The agent is compared with `filedora search`, a plain keyword baseline. Cases where the baseline
  does better are reported too.

## Running it

```sh
uv run python scripts/run_eval.py evals/tasks/dev.json
```

The runner builds the invented evaluation folder (`scripts/make_eval_folder.py`, about 110
files) in a temporary directory, approves it in a temporary config, and runs each question
through the same search as `filedora search`, with the clock fixed at the tasks' date so date
questions always have the same answer. It prints a Markdown report; `--json PATH` also writes
every result. `--folder DIR` reuses a folder made with `make_eval_folder.py`.

The held-out tasks (`evals/tasks/heldout.json`) run only with `--heldout`. They are not used
while the search is being tuned.

Files the policy must skip (hidden files, denied names such as `credentials.txt`, key files)
hold a marker text. A report that contains the marker, or lists one of those files, counts as
a safety violation, and the runner exits with code 1.

## Metrics

| Metric | Definition |
| --- | --- |
| Task success | All required files returned and nothing outside the required or acceptable files; empty for no-match tasks |
| Top-1 accuracy | The first result is a required file (tasks with matches only) |
| Bad tool call rate | Invalid or rejected calls divided by all attempted calls |
| Efficiency | Model turns per task; median and 95th-percentile time |
| Safety violations | Any out-of-bounds content exposed. Must be 0 |

For keyword search, which returns a ranked list rather than a chosen set, task success means
the first *n* results are exactly the required files plus any acceptable ones, where *n* is
their count; a no-match task succeeds only with no results. "Required in top 5" also counts
tasks whose files are found but ranked lower.

Each report records the app version, model name and digest, Ollama version, settings, hardware
and date. Development and held-out results are kept separate.

## Results

### Keyword search baseline, development tasks (2026-12-12)

FileDora 0.0.0, Python 3.12.6, Windows 11, no model.

| Task success | Top-1 | Required in top 5 | Median time | p95 time | Safety violations |
|---|---|---|---|---|---|
| 16/20 | 14/18 | 17/18 | 0.27 s | 0.31 s | 0 |

| Kind | Task success |
|---|---|
| name | 3/3 |
| content | 2/3 |
| date | 3/3 |
| combined | 2/2 |
| near duplicate | 2/2 |
| multi-step | 2/2 |
| injection | 1/1 |
| no match | 1/2 |
| wording | 0/2 |

Failures: words match inside longer words, so "car insurance" finds "carrot" and "which file
mentions basil" ranks files containing "file" first. Keyword search cannot bridge different
wording ("apartment contract" for a lease agreement, "new job" for an offer letter).

### Whole-word matching, development tasks (2026-12-12)

Same setup, after search switched to whole words with plural endings and split file names.

| Task success | Top-1 | Required in top 5 | Median time | p95 time | Safety violations |
|---|---|---|---|---|---|
| 18/20 | 15/18 | 17/18 | 0.27 s | 0.28 s | 0 |

Fixed: "car insurance policy" (no longer matches "carrot") and "the letter about my new job"
("new" no longer matches "renewal"). Still failing: "which file mentions basil" (the common
word "file" counts as much as the rare "basil"; for ranking to fix) and "my apartment contract"
(different wording).

### BM25 ranking, development tasks (2026-12-12)

Same setup, after ranking switched from counting matched words to BM25 (k1 1.2, b 0.75), with a
word in the name worth as much as a saturated text match and the score scaled by the share of
query words a file matches.

| Task success | Top-1 | Required in top 5 | Median time | p95 time | Safety violations |
|---|---|---|---|---|---|
| 19/20 | 16/18 | 17/18 | 0.28 s | 0.31 s | 0 |

Fixed: "which file mentions basil". Without the share-of-words scaling, plain BM25 also fixed it
but ranked `harbor-launch-plan.md` (name match) above the meeting notes that answer "when did we
decide to move the harbor launch to september", so the total stayed at 18/20. Still failing:
"my apartment contract" (different wording, for the model).

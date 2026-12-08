# 0006. Code searches, the model picks

Date: 2026-12-08 · Status: accepted

## Context

`filedora ask` lets the model drive the search: it calls `search_text`, `search_files` and
`read_file` as it sees fit, up to 6 model requests, then calls `finish`. On an ordinary laptop
each model request takes seconds, so model requests are the main cost of a question. Searching,
filtering by date and ranking are fast and predictable in code. Reading files once per question
(0005) made repeated searches cheap, but the model still decides every step.

What only the model adds is understanding: that a question about an "internship offer" may be
answered by a letter that confirms a "placement", and which of several matching files actually
answers the question. Most questions are about one to three stand-alone files.

## Decision

`filedora ask` uses a fixed flow in which code searches and the model picks:

1. **Two things at once.** Code runs the keyword search with the question's own words. This
   first search scans the folders and reads every text file and PDF into the question's cache.
   Meanwhile one model call (`suggest_words`) returns other wording for the question and,
   optionally, a date range and file types. That call is sent only the question, never anything
   from the files.
2. **Code searches again** with the question's words and the model's, on the cache. Files
   matching more distinct words rank first, then newer files. Files that fit the suggested dates
   and types move to the front, but nothing is dropped for not fitting, so a misread date cannot
   hide the right file. The top 8 become candidates.
3. **The model picks** from the candidates with `finish`, or calls `search_again` once with new
   words when none fit.

If the first model call fails, times out or gives no valid suggestion, the flow goes on with the
keyword results alone; that call is not repaired. All the agent loop's rules still apply: model
output is untrusted and checked strictly, only IDs the model was shown can be chosen, the results
come from FileDora's own records, the model sees paths only relative to their approved folder,
and the trace holds no text.

- **Tool calls, for now.** The model answers both steps through tool calls, as every model
  FileDora accepts must support them. Models without tool calling could later answer in Ollama's
  JSON format instead.
- **The agent loop is not offered as an option.** It needs more model requests than the flow, so
  it is slower still. Its code stays for now; whether to remove it is decided after the model
  trials.
- **One retry.** Without `search_again`, a poor first guess at wording gets no second chance.

## Consequences

- Usually 2 model requests per question instead of up to 6, and the first one overlaps the
  slowest search of the question (scanning and reading the files), which also hides the time the
  model takes to load.
- The model's job is narrower (suggest words, then choose), which suits small local models.
- The model can no longer read more of a file than the candidates' snippets before choosing.
  Whether that costs accuracy is measured in the model trials.
- Only the top 8 candidates of the keyword ranking reach the model; a file that matches none of
  the words, or ranks lower, cannot be chosen unless `search_again` finds it.
- The agent loop's code is kept but unused until the trials show whether it is still needed.
- Not done yet: skipping the wait for the model's words when the keyword search already found a
  strong match. The trials will show whether it is worth it.

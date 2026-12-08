# 0005. Search the text of PDF files in v1

Date: 2026-12-08 · Status: accepted

## Context

FileDora v1 searched the text of `.txt` and `.md` files only. Many of the files people look for
are PDFs: letters, reports, receipts and forms. Without PDF text, a question about what a
document says can only be answered from its file name. Trying FileDora on sample questions
confirmed this: questions worded like the text of a PDF found nothing.

Reading PDFs brings new risks. A PDF is a complex format, parsers can be slow or crash on
malformed files, and a single file can expand into a very large amount of text.

## Decision

Text PDFs are searched in v1, as milestone 3.5 "Documents":

- **Each file is read at most once per question.** Searches in one question share one scan of
  the approved folders and keep the text they read in memory only, up to a fixed limit. Nothing
  is written to disk, and the text is dropped when the question ends. This comes first, so that
  PDF text is not extracted again for every search.
- **PDF text is extracted in a separate child process** with time and output limits, so a
  malformed or very large file cannot hang or crash FileDora.
- **New skip reasons** report PDFs that are not searched: encrypted, no text (for example a
  scanned page), too large, or failed to parse. They are counted like the existing reasons.
- **Library:** `pypdf` (BSD-3-Clause, pure Python), kept behind one function so it can be
  replaced if its text quality turns out to be poor. It is added as a dependency with the PDF
  extraction change, not before.
- **Scanned PDFs (OCR) stay out of v1.**

## Consequences

- FileDora can answer questions about what a PDF says, not only about its name.
- One more dependency, and PDF handling needs its own safety tests: malformed, encrypted,
  oversized and slow files must be skipped and reported, on Windows and Linux.
- Searches that cover PDFs are slower than text-only searches, mostly on the first search of a
  question. Later searches in the same question reuse the extracted text.
- Other libraries were considered. `pypdfium2` (Apache-2.0 or BSD-3-Clause) is the main
  alternative if `pypdf`'s text quality is not good enough, and `pdfminer.six` (MIT) is another
  option. `PyMuPDF` was ruled out because of its AGPL licence: FileDora accepts only permissively
  licensed dependencies.

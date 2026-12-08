# Security policy

## Supported versions

Only the latest release of FileDora receives security fixes. FileDora has not been released yet.

## Reporting a vulnerability

**Please do not open a public issue.** Report privately through GitHub's
[private vulnerability reporting](https://github.com/jomajoka/filedora/security/advisories/new)
(Security tab → "Report a vulnerability").

Please include the version, your operating system and the steps to reproduce it, using
**invented data only**.

The maintainer aims to acknowledge reports within 7 days, and no later than 14, and will keep you
updated on the fix. These are goals, not guarantees. You will be credited in the advisory unless
you ask not to be.

## Threat model

FileDora lets a language model choose which searches to run over your files. It treats the
model's output, file names and file contents as **untrusted**. Its protections are enforced in
code, not in the prompt:

- **Approved folders only.** Only you can approve folders, through the CLI. FileDora refuses
  drive roots, your whole home directory, network paths, system directories and linked folders.
- **One file policy module.** Every file access is checked there. It does not follow symbolic
  links, junctions or other reparse points. It compares real paths by component, so `Notes-private`
  is not treated as being inside `Notes`. It rechecks a file immediately before opening it, and
  skips hidden files, files with several hard links and sensitive names such as `.env*`, `.ssh`,
  `*.pem`, `*.key` and `id_rsa*`.
- **No paths from the model.** The model refers to files by IDs that last for one run, never by
  path.
- **Read-only, bounded tools.** There are no tools that write, delete, run commands or open files,
  and every tool has size, count and time limits.
- **Local network only.** FileDora connects only to an Ollama server on a loopback IP address
  such as `127.0.0.1` (host names, even `localhost`, are refused), with redirects and proxies
  disabled. It refuses cloud models and runs only if it can establish that
  inference is local. It downloads no models and sends no telemetry.
- **PDFs are parsed in a separate process.** The file policy reads a PDF's bytes with the same
  checks as any file, and only those bytes go to a worker process, which never gets a path and
  opens no files. It runs in Python's isolated mode, and each PDF has limits: 20 MiB, 5 s, and
  1 MiB of text, with 30 s for all PDFs in one question and 512 MiB of worker memory on Linux. A
  PDF that breaks a limit, needs a password, has no text or cannot be parsed is skipped and
  reported, and the next PDF still works.
- **Safe output.** Terminal control characters, invisible format characters, surrogates and
  line or paragraph separators (Unicode categories Cc, Cf, Cs, Zl and Zp), and the tag
  characters, are shown as visible escapes in everything printed on screen.
  Questions, transcripts and file contents are not written to disk.

For what each skip reason in search output means, see
[What FileDora skips and why](docs/ARCHITECTURE.md#what-filedora-skips-and-why).

## Known limits

- **Windows and Linux only.** On any other operating system, including macOS, FileDora refuses
  to approve folders or search, because its checks for links, network drives, system folders,
  hidden files and case-insensitive paths are not implemented there.
- FileDora is **not an operating system sandbox**. It runs with your user permissions.
- A hostile process on your machine could change a file between FileDora's check and its open
  (a race condition). FileDora narrows that window but cannot close it.
- The deny list of sensitive file names will not catch every secret. Don't approve folders that
  hold secrets.
- Ollama is separate software that FileDora trusts.
- PDFs are parsed by the `pypdf` library. A parser bug could still be triggered by a crafted PDF;
  the worker process and its limits contain hangs, crashes and floods, but on Windows the
  worker has no memory limit beyond pypdf's own decompression caps.
- Text inside your files could still mislead the model about which results to pick
  (prompt injection). It cannot widen what FileDora can access, but it can affect the answer.

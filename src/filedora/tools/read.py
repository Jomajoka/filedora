"""``read_file``: read part of a text file found earlier in this run.

Files are read by ID only, so the model can never name a path to open. Only ``.txt`` and ``.md``
files are read, through the file policy, and the text returned is bounded by line and character
limits.
"""

from filedora.policy.access import FileSkipped, SkipReason
from filedora.tools.context import ToolContext, extension_of
from filedora.tools.schemas import TEXT_EXTENSIONS, ReadFileArgs
from filedora.types import ReadResponse, ToolError


def read_file(ctx: ToolContext, args: ReadFileArgs) -> ReadResponse | ToolError:
    entry = ctx.files.get(args.file_id)
    if entry is None:
        return ToolError(
            code="unknown_file_id",
            message=f"No file has the ID {args.file_id} in this run. Use an ID from a search.",
        )
    if extension_of(entry.path) not in TEXT_EXTENSIONS:
        return ToolError(
            code="not_text_file",
            message=f"File {args.file_id} is not a .txt or .md file, so it cannot be read.",
        )
    try:
        if entry.size_bytes > ctx.limits.max_file_bytes:
            raise FileSkipped(SkipReason.TOO_LARGE)
        text = ctx.policy.read_text(entry, max_bytes=ctx.limits.max_file_bytes)
    except FileSkipped as e:
        return ToolError(
            code="file_unavailable",
            message=f"File {args.file_id} cannot be read ({e.reason.value}).",
        )

    lines = split_lines(text)
    start = args.start_line - 1
    if start and start >= len(lines):
        return ToolError(
            code="invalid_arguments",
            message=f"start_line is past the end of file {args.file_id} ({len(lines)} lines).",
        )
    max_lines = min(args.max_lines or ctx.limits.max_read_lines, ctx.limits.max_read_lines)
    chosen = lines[start : start + max_lines]
    body = "\n".join(chosen)
    cut = len(body) > ctx.limits.max_read_chars
    if cut:
        body = body[: ctx.limits.max_read_chars]
    line_count = body.count("\n") + 1 if chosen else 0

    return ReadResponse(
        file=ctx.record(entry),
        start_line=args.start_line,
        line_count=line_count,
        total_lines=len(lines),
        text=body,
        truncated=cut or start + len(chosen) < len(lines),
    )


def split_lines(text: str) -> list[str]:
    """Split on line breaks the way text editors number lines (``\\r\\n``, ``\\r`` or ``\\n``)."""
    if not text:
        return []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines[-1] == "":
        lines.pop()
    return lines

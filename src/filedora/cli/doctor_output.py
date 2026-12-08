"""How ``filedora doctor`` shows its checks, and which exit code it uses."""

from collections.abc import Iterable, Sequence

from filedora.cli.exit_codes import ExitCode
from filedora.cli.sanitize import sanitize
from filedora.engine.service import Check, CheckArea, CheckStatus

_CONFIG_AREAS = frozenset({CheckArea.CONFIG, CheckArea.FOLDER})


def to_text(checks: Sequence[Check]) -> Iterable[str]:
    """One ``STATUS AREA MESSAGE`` line per check, then a summary line."""
    for check in checks:
        yield f"{check.status.value:<5}{check.area.value:<7}{sanitize(check.message)}"
    fails = sum(check.status is CheckStatus.FAIL for check in checks)
    warns = sum(check.status is CheckStatus.WARN for check in checks)
    if fails:
        yield f"Problems found: {fails}. See the lines marked fail."
    elif warns:
        yield f"No problems found. Warnings: {warns}."
    else:
        yield "All checks passed."


def exit_code(checks: Sequence[Check]) -> ExitCode:
    """2 if the config or a folder failed, else 3 if Ollama or the model failed, else 0.

    Warnings never change the exit code.
    """
    failed = {check.area for check in checks if check.status is CheckStatus.FAIL}
    if failed & _CONFIG_AREAS:
        return ExitCode.USAGE_OR_CONFIG
    if failed:
        return ExitCode.MODEL_UNAVAILABLE
    return ExitCode.OK

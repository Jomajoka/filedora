"""Exit codes. These are a public interface: don't change their meaning."""

from enum import IntEnum


class ExitCode(IntEnum):
    OK = 0
    """Completed, including when nothing matched."""
    INTERNAL_ERROR = 1
    USAGE_OR_CONFIG = 2
    MODEL_UNAVAILABLE = 3
    """Ollama or the model is unavailable or was refused."""
    AGENT_STOPPED = 4
    """The agent stopped at a limit or could not produce a valid answer."""

"""The current time and the local timezone, injected so tests and evaluations are repeatable."""

from datetime import datetime
from typing import Protocol

from filedora.types import utc_offset_aware


class Clock(Protocol):
    def now(self) -> datetime:
        """The current local time, with its UTC offset."""
        ...

    def local_time(self, timestamp: float) -> datetime:
        """A POSIX timestamp (such as a file's modified time) as local time, with offset."""
        ...


class SystemClock:
    """The computer's clock and timezone, including daylight saving changes."""

    def now(self) -> datetime:
        return datetime.now().astimezone()

    def local_time(self, timestamp: float) -> datetime:
        return datetime.fromtimestamp(timestamp).astimezone()


class FixedClock:
    """A clock stopped at ``now``. Timestamps are shown in ``now``'s timezone."""

    def __init__(self, now: datetime) -> None:
        if not utc_offset_aware(now):
            raise ValueError("FixedClock needs a time with a timezone")
        self._now = now

    def now(self) -> datetime:
        return self._now

    def local_time(self, timestamp: float) -> datetime:
        return datetime.fromtimestamp(timestamp, tz=self._now.tzinfo)

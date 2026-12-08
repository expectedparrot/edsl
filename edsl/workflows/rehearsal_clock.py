"""Context-local virtual time for explicitly scripted rehearsal advances only."""

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
import math

_current = ContextVar("workflow_rehearsal_clock", default=None)


def now():
    clock = _current.get()
    return clock.value if clock is not None else datetime.now(timezone.utc)


class RehearsalClock:
    def __init__(self):
        self.value = datetime(2000, 1, 1, tzinfo=timezone.utc)
        self.elapsed = 0

    def advance(self, seconds):
        if (
            type(seconds) not in (int, float)
            or not math.isfinite(seconds)
            or not 0 < seconds <= 86400
        ):
            raise ValueError(
                "Rehearsal clock advances must be finite seconds in (0, 86400]"
            )
        self.value += timedelta(seconds=seconds)
        self.elapsed += seconds


@contextmanager
def simulated_clock():
    clock = RehearsalClock()
    token = _current.set(clock)
    try:
        yield clock
    finally:
        _current.reset(token)

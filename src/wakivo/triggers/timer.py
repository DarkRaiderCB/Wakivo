from __future__ import annotations

import re
import threading
import time

_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
_TOKEN = re.compile(r"(\d+(?:\.\d+)?)([smhd]?)")


def parse_duration(text: str) -> float:
    """Parse `90s`, `20m`, `2h`, `1h30m`, or a bare number of seconds."""
    raw = text.strip().lower()
    if not raw:
        raise ValueError("empty duration")

    total = 0.0
    position = 0
    for match in _TOKEN.finditer(raw):
        if match.start() != position:
            break
        position = match.end()
        total += float(match.group(1)) * _UNIT_SECONDS[match.group(2) or "s"]

    if position != len(raw):
        raise ValueError(f"could not parse duration: {text!r}")
    if total <= 0:
        raise ValueError("duration must be greater than zero")
    return total


def format_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h{minutes:02d}m{secs:02d}s"
    if minutes:
        return f"{minutes}m{secs:02d}s"
    return f"{secs}s"


class TimerTrigger:
    """Hold the wakelock for a fixed duration."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self.description = f"for {format_duration(seconds)}"
        self._condition = threading.Condition()
        self._done = False
        self._deadline = None

    def arm(self):
        with self._condition:
            if self._deadline is None:
                self._deadline = time.monotonic() + self.seconds
            return self._deadline

    def extend(self, seconds):
        with self._condition:
            if self._done or self.arm() <= time.monotonic():
                raise ValueError("Timer expired")
            if not 0 < seconds <= threading.TIMEOUT_MAX - self.seconds:
                raise ValueError("Extension outside timer range")
            self.seconds += seconds
            self.description = f"for {format_duration(self.seconds)}"
            self._deadline += seconds
            self._condition.notify_all()
            return self._deadline

    def wait(self) -> int:
        with self._condition:
            while not self._done:
                remaining = self.arm() - time.monotonic()
                if remaining <= 0:
                    self._done = True
                    break
                self._condition.wait(min(remaining, threading.TIMEOUT_MAX))
        return 0

    def cancel(self) -> None:
        with self._condition:
            self._done = True
            self._condition.notify_all()


class IndefiniteTrigger:
    """Hold the wakelock until interrupted."""

    description = "until interrupted (Ctrl-C)"

    def __init__(self, *, timeout: float | None = None) -> None:
        self._timeout = timeout
        self._stop = threading.Event()

    def wait(self) -> int:
        # Protected no-timer sessions keep the stopwatch but end before
        # the native approval expires. Ordinary sessions have no deadline.
        if self._timeout is not None:
            self._stop.wait(self._timeout)
            return 0
        # Waiting in slices keeps Ctrl-C responsive on Windows, where an
        # untimed wait swallows the interrupt.
        while not self._stop.wait(0.5):
            pass
        return 0

    def cancel(self) -> None:
        self._stop.set()

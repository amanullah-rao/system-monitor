# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Amanullah

"""Remembers when CPU, memory or graphics stayed under heavy load, day by day.

Each period is one line of JSON in %LOCALAPPDATA%\\System Monitor. Lines are only
ever added while the app runs, so a crash or a locked file can't lose earlier
ones; a period still going on is written again now and then, and the last line
for it counts.
"""

import json
import os
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QObject

from system_monitor import SystemReading

KINDS = ("cpu", "ram", "gpu")
KEEP_DAYS = 90
# Load is judged by its average over this long, so a one-second spike isn't a
# period and a one-second dip doesn't end one.
WINDOW_SECONDS = 10
# A period ends once the average falls this far below the level.
RECOVERY_PERCENT = 5
# A longer gap between readings means the PC slept.
MAX_READING_GAP_SECONDS = 15
# How often a period still going on is saved: this, or a tenth of its length.
CHECKPOINT_SECONDS = 60


def history_file() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "System Monitor" / "load_history.jsonl"


@dataclass(frozen=True)
class LoadPeriod:
    kind: str  # one of KINDS
    start: float
    end: float
    peak: float
    average: float
    app: str = ""  # the busiest app; empty when unknown

    @property
    def seconds(self) -> float:
        return max(0.0, self.end - self.start)

    @property
    def day(self) -> date:
        return datetime.fromtimestamp(self.start).date()


class LoadDetector:
    """Finds the periods in which one reading stays at or above a level."""

    def __init__(self, kind: str, level: float = 90) -> None:
        self.kind = kind
        self.level = level
        self._window: deque[tuple[float, float]] = deque()
        self._apps: dict[str, float] = {}
        self._start: float | None = None
        self._reset_period()

    def _reset_period(self) -> None:
        self._start = None
        self._end = 0.0
        self._peak = 0.0
        self._apps = {}
        # Totals up to the last high reading, and those since then: a dip at
        # the very end isn't part of the period.
        self._sum = self._count = 0.0
        self._pending_sum = self._pending_count = 0.0

    def current(self) -> LoadPeriod | None:
        if self._start is None:
            return None
        return LoadPeriod(
            kind=self.kind,
            start=round(self._start, 1),
            end=round(self._end, 1),
            peak=round(self._peak, 1),
            average=round(self._sum / self._count, 1) if self._count else 0.0,
            app=max(self._apps, key=self._apps.get) if self._apps else "",
        )

    def finish(self) -> LoadPeriod | None:
        """End the period, if there is one, and return it."""
        period = self.current()
        self._reset_period()
        self._window.clear()
        return period

    def _take(self, at: float, value: float) -> None:
        self._pending_sum += value
        self._pending_count += 1
        if value >= self.level:
            self._sum += self._pending_sum
            self._count += self._pending_count
            self._pending_sum = self._pending_count = 0.0
            self._end = at
            self._peak = max(self._peak, value)

    def update(
        self, at: float, value: float | None, apps: dict[str, float] | None = None
    ) -> LoadPeriod | None:
        """Add a reading; returns a period when this reading ends it."""
        ended = None
        if self._window and (
            value is None
            or not 0 <= at - self._window[-1][0] <= MAX_READING_GAP_SECONDS
            # Each day has its own record, so a period is split at midnight.
            or datetime.fromtimestamp(at).date()
            != datetime.fromtimestamp(self._window[-1][0]).date()
        ):
            ended = self.finish()
        if value is None:
            return ended
        self._window.append((at, value))
        while at - self._window[0][0] > WINDOW_SECONDS:
            self._window.popleft()
        average = sum(v for _, v in self._window) / len(self._window)
        if self._start is None:
            full = at - self._window[0][0] >= WINDOW_SECONDS * 0.8
            if full and average >= self.level:
                high = [index for index, (_, v) in enumerate(self._window) if v >= self.level]
                if high:
                    self._start = self._window[high[0]][0]
                    for moment, earlier in list(self._window)[high[0]:]:
                        self._take(moment, earlier)
        else:
            self._take(at, value)
        if self._start is not None:
            for name, share in (apps or {}).items():
                self._apps[name] = self._apps.get(name, 0.0) + share
            if average < self.level - RECOVERY_PERCENT:
                ended = self.finish()
        return ended


class LoadHistoryFile:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path or history_file()

    def append(self, period: LoadPeriod) -> bool:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._path, "a", encoding="utf-8") as out:
                # The line break comes first, so a line cut short by a crash
                # doesn't spoil this one too.
                out.write("\n" + json.dumps(asdict(period), ensure_ascii=False))
        except OSError:
            return False
        return True

    def read(self) -> list[LoadPeriod]:
        """Every period, oldest first; damaged lines are skipped."""
        try:
            text = self._path.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            return []
        found: dict[tuple[str, float], LoadPeriod] = {}
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                data = json.loads(line)
                period = LoadPeriod(
                    kind=str(data["kind"]),
                    start=float(data["start"]),
                    end=float(data["end"]),
                    peak=float(data["peak"]),
                    average=float(data["average"]),
                    app=str(data.get("app", "")),
                )
                period.day  # noqa: B018 - raises for a time that can't be a date
            except (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError):
                continue
            if period.kind in KINDS:
                found[(period.kind, period.start)] = period
        return sorted(found.values(), key=lambda period: period.start)

    def tidy(self, today: date | None = None) -> None:
        """Drop old days and the earlier lines of saved-again periods."""
        cutoff = (today or date.today()) - timedelta(days=KEEP_DAYS)
        try:
            lines = sum(1 for line in self._path.read_bytes().splitlines() if line.strip())
        except OSError:
            return
        kept = [period for period in self.read() if period.day > cutoff]
        if len(kept) == lines:
            return
        temporary = self._path.with_suffix(".tmp")
        try:
            with open(temporary, "w", encoding="utf-8") as out:
                for period in kept:
                    out.write("\n" + json.dumps(asdict(period), ensure_ascii=False))
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, self._path)
        except OSError:
            pass

    def clear(self) -> bool:
        try:
            self._path.unlink(missing_ok=True)
        except OSError:
            return False
        return True


def _app_shares(processes, share) -> dict[str, float]:
    """Load by app name, adding up apps that run as several processes."""
    found: dict[str, float] = {}
    for process in processes:
        found[process.name] = found.get(process.name, 0.0) + share(process)
    return found


class LoadRecorder(QObject):
    """Watches the readings and saves periods of heavy load."""

    def __init__(self, file: LoadHistoryFile | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._file = file or LoadHistoryFile()
        self._file.tidy()
        self._enabled = True
        self._detectors = {kind: LoadDetector(kind) for kind in KINDS}
        self._saved: dict[str, float] = {}
        # Periods that couldn't be saved yet, such as when the file was locked.
        self._unsaved: list[LoadPeriod] = []

    @property
    def level(self) -> float:
        return self._detectors["cpu"].level

    @property
    def enabled(self) -> bool:
        return self._enabled

    def configure(self, enabled: bool, level: float) -> None:
        if (enabled, level) == (self._enabled, self.level):
            return
        self.finish()
        self._enabled = enabled
        for detector in self._detectors.values():
            detector.level = level

    def add_reading(self, reading: SystemReading) -> None:
        if not self._enabled:
            return
        loads = [gpu.utilization for gpu in reading.gpus if gpu.utilization is not None]
        values = {
            "cpu": (
                reading.cpu_percent,
                _app_shares(reading.processes, lambda process: process.cpu_percent),
            ),
            "ram": (
                reading.memory_percent,
                _app_shares(reading.processes_by_memory, lambda process: process.memory_mb),
            ),
            "gpu": (
                max(loads) if loads else None,
                {reading.gpu_top_app: 1.0} if reading.gpu_top_app else {},
            ),
        }
        for kind, (value, apps) in values.items():
            detector = self._detectors[kind]
            ended = detector.update(reading.timestamp, value, apps)
            if ended is not None:
                self._save(ended)
            current = detector.current()
            if current is None:
                self._saved.pop(kind, None)
                continue
            pause = max(CHECKPOINT_SECONDS, current.seconds / 10)
            if time.monotonic() - self._saved.get(kind, -float("inf")) >= pause:
                self._saved[kind] = time.monotonic()
                self._save(current)

    def _save(self, period: LoadPeriod) -> None:
        self._unsaved.append(period)
        while self._unsaved and self._file.append(self._unsaved[0]):
            self._unsaved.pop(0)
        del self._unsaved[:-200]

    def checkpoint(self) -> None:
        """Save what's going on now, such as before Windows shuts down."""
        for detector in self._detectors.values():
            current = detector.current()
            if current is not None:
                self._save(current)

    def finish(self) -> None:
        for detector in self._detectors.values():
            ended = detector.finish()
            if ended is not None:
                self._save(ended)
        self._saved.clear()

    def periods(self) -> list[LoadPeriod]:
        """Every saved period and those going on now, oldest first."""
        found = {(period.kind, period.start): period for period in self._file.read()}
        going_on = [detector.current() for detector in self._detectors.values()]
        for period in [*self._unsaved, *going_on]:
            if period is not None:
                found[(period.kind, period.start)] = period
        return sorted(found.values(), key=lambda period: period.start)

    def is_going_on(self, period: LoadPeriod) -> bool:
        current = self._detectors[period.kind].current()
        return current is not None and current.start == period.start

    def clear(self) -> bool:
        if not self._file.clear():
            return False
        self._unsaved.clear()
        self._saved.clear()
        for detector in self._detectors.values():
            detector.finish()
        return True

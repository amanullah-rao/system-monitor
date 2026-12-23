# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Amanullah

"""Internet data used per day, counted while the app runs."""

import json
import os
import shutil
import time
from datetime import date, timedelta
from pathlib import Path

# Days of history kept; older days are dropped when saving.
KEEP_DAYS = 400
SAVE_EVERY_SECONDS = 60
# How soon to try again when the file couldn't be read.
RETRY_SECONDS = 5


def usage_file() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "System Monitor" / "data_usage.json"


class DataUsageTracker:
    """Received and sent bytes per local calendar day, saved to a small JSON file."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or usage_file()
        # "2026-10-21": [received, sent]
        self._days: dict[str, list[int]] = {}
        self._dirty = False
        # Nothing is saved until the earlier days have been read; saving
        # without them would erase them.
        self._loaded = False
        self._last_load = -float("inf")
        self._load()
        self._last_save = time.monotonic()

    @staticmethod
    def _read(path: Path) -> dict[str, list[int]] | None:
        """The days in a file, or None if its contents are damaged.

        Raises OSError when the file can't be read at all.
        """
        try:
            days = json.loads(path.read_bytes().decode("utf-8"))["days"]
            return {str(day): [int(value[0]), int(value[1])] for day, value in days.items()}
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            return None

    def _load(self) -> None:
        """Read the earlier days and add them to what's been counted so far."""
        self._last_load = time.monotonic()
        backup = self._path.with_suffix(".bak")
        try:
            days = self._read(self._path)
            if days is None:
                # Damaged, such as by a power cut: keep it aside, use the backup.
                try:
                    days = self._read(backup)
                except FileNotFoundError:
                    days = None
                os.replace(self._path, self._path.with_suffix(".damaged"))
            else:
                try:
                    shutil.copyfile(self._path, backup)
                except OSError:
                    pass
        except FileNotFoundError:
            days = {}
        except OSError:
            return  # Locked for a moment, perhaps by antivirus; tried again later.
        for day, (received, sent) in (days or {}).items():
            counted = self._days.setdefault(day, [0, 0])
            counted[0] += received
            counted[1] += sent
        self._loaded = True

    def add(self, received: int, sent: int, today: date | None = None) -> None:
        if received <= 0 and sent <= 0:
            return
        day = self._days.setdefault((today or date.today()).isoformat(), [0, 0])
        day[0] += max(0, received)
        day[1] += max(0, sent)
        self._dirty = True
        if not self._loaded and time.monotonic() - self._last_load >= RETRY_SECONDS:
            self._load()
        if time.monotonic() - self._last_save >= SAVE_EVERY_SECONDS:
            self.save(today)

    def today(self, today: date | None = None) -> tuple[int, int]:
        received, sent = self._days.get((today or date.today()).isoformat(), (0, 0))
        return received, sent

    def month(self, today: date | None = None) -> tuple[int, int]:
        prefix = (today or date.today()).isoformat()[:7]
        days = [value for day, value in self._days.items() if day.startswith(prefix)]
        return sum(day[0] for day in days), sum(day[1] for day in days)

    def last_days(
        self, count: int = 30, today: date | None = None
    ) -> list[tuple[date, int, int]]:
        """(day, received, sent) for the last `count` days, oldest first.

        Days with nothing recorded count as zero.
        """
        end = today or date.today()
        days = []
        for back in range(count - 1, -1, -1):
            day = end - timedelta(days=back)
            received, sent = self._days.get(day.isoformat(), (0, 0))
            days.append((day, received, sent))
        return days

    def save(self, today: date | None = None) -> None:
        if not self._dirty:
            return
        # Counted as an attempt even if it fails, so a read-only folder
        # isn't retried on every sample.
        self._last_save = time.monotonic()
        if not self._loaded:
            self._load()
            if not self._loaded:
                return
        cutoff = ((today or date.today()) - timedelta(days=KEEP_DAYS)).isoformat()
        self._days = {day: value for day, value in self._days.items() if day >= cutoff}
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._path.with_suffix(".tmp")
            with open(temporary, "w", encoding="utf-8") as out:
                out.write(json.dumps({"days": self._days}))
                # On the disk before the rename, so a power cut can't leave
                # an empty file in place of the old one.
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, self._path)
        except OSError:
            return
        self._dirty = False

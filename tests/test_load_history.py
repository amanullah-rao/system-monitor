# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Amanullah

"""Checks for the load history and GPU counters, with made-up readings and
temporary files only."""

import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gpu_counters  # noqa: E402
import load_history  # noqa: E402
import system_monitor  # noqa: E402
from load_history import LoadDetector, LoadHistoryFile, LoadPeriod, LoadRecorder  # noqa: E402

NOON = datetime(2026, 12, 20, 12, 0).timestamp()


def run(detector: LoadDetector, values, start: float = NOON, step: float = 1, apps=None) -> list:
    ended = [detector.update(start + i * step, v, apps) for i, v in enumerate(values)]
    return [period for period in ended if period is not None]


class DetectorTests(unittest.TestCase):
    def test_a_busy_time_is_recorded_from_start_to_end(self) -> None:
        for step in (0.5, 1, 2, 5):  # every refresh rate the app offers
            count = int(60 / step)
            quiet = [10] * int(30 / step)
            found = run(LoadDetector("cpu"), quiet + [96] * count + quiet, step=step)
            self.assertEqual(len(found), 1, step)
            self.assertAlmostEqual(found[0].start, NOON + 30, delta=0.1)
            self.assertAlmostEqual(found[0].seconds, 60 - step, delta=0.1)
            self.assertEqual((found[0].peak, found[0].average), (96, 96))

    def test_a_short_spike_is_not(self) -> None:
        self.assertEqual(run(LoadDetector("cpu"), [10] * 20 + [100] * 4 + [10] * 20), [])

    def test_a_short_dip_does_not_split_it(self) -> None:
        found = run(LoadDetector("cpu"), [99] * 30 + [70] + [99] * 30 + [5] * 20)
        self.assertEqual(len(found), 1)

    def test_sleep_and_midnight_split_it(self) -> None:
        detector = LoadDetector("ram")
        run(detector, [95] * 60)
        after_sleep = detector.update(NOON + 7200, 95)
        self.assertAlmostEqual(after_sleep.end, NOON + 59, delta=0.1)
        midnight = datetime(2026, 12, 21).timestamp()
        detector = LoadDetector("ram")
        first = run(detector, [95] * 120, start=midnight - 60)
        self.assertEqual([p.day for p in first], [date(2026, 12, 20)])
        self.assertEqual(detector.current().day, date(2026, 12, 21))
        self.assertAlmostEqual(detector.current().start, midnight, delta=0.1)

    def test_the_busiest_app_is_named(self) -> None:
        found = run(LoadDetector("cpu"), [95] * 30 + [5] * 20, apps={"a.exe": 20, "b.exe": 60})
        self.assertEqual(found[0].app, "b.exe")


def reading(at: float, cpu: float = 5, gpu: float | None = None) -> SimpleNamespace:
    process = SimpleNamespace(name="game.exe", cpu_percent=cpu, memory_mb=100)
    return SimpleNamespace(
        timestamp=at, cpu_percent=cpu, memory_percent=40,
        processes=(process,), processes_by_memory=(process,),
        gpus=(SimpleNamespace(utilization=gpu),), gpu_top_app="game.exe" if gpu else "",
    )


class FileTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "load_history.jsonl"
        self.file = LoadHistoryFile(self.path)

    def period(self, start: float = NOON, end: float = NOON + 60) -> LoadPeriod:
        return LoadPeriod("cpu", start, end, 99, 95, "앱.exe")

    def test_the_latest_line_of_a_period_counts(self) -> None:
        self.file.append(self.period(end=NOON + 60))
        self.file.append(self.period(end=NOON + 120))
        self.assertEqual(self.file.read(), [self.period(end=NOON + 120)])

    def test_a_damaged_line_loses_only_itself(self) -> None:
        self.file.append(self.period())
        with open(self.path, "ab") as out:
            out.write(b'\n{"kind": "cpu", "sta\xff\0')
        self.file.append(self.period(start=NOON + 500, end=NOON + 600))
        self.assertEqual(len(self.file.read()), 2)

    def test_tidy_drops_old_days_and_repeats(self) -> None:
        old = NOON - 200 * 86400
        self.file.append(self.period(old, old + 60))
        self.file.append(self.period(end=NOON + 30))
        self.file.append(self.period())
        self.file.tidy(date(2026, 12, 20) + timedelta(days=1))
        self.assertEqual(self.file.read(), [self.period()])
        self.assertEqual(len(self.path.read_text(encoding="utf-8").split("\n")), 2)

    def test_recorder_saves_while_it_goes_on(self) -> None:
        recorder = LoadRecorder(self.file)
        for second in range(40):
            recorder.add_reading(reading(NOON + second, cpu=97, gpu=99))
        # Already on disk, should the PC hang now.
        self.assertEqual({p.kind for p in self.file.read()}, {"cpu", "gpu"})
        self.assertTrue(all(recorder.is_going_on(p) for p in recorder.periods()))
        recorder.finish()
        saved = self.file.read()
        self.assertEqual({(p.kind, p.app, round(p.seconds)) for p in saved},
                         {("cpu", "game.exe", 39), ("gpu", "game.exe", 39)})
        self.assertTrue(recorder.clear())
        self.assertEqual(recorder.periods(), [])

    def test_a_locked_file_is_written_later(self) -> None:
        recorder = LoadRecorder(self.file)
        with mock.patch.object(load_history, "open", side_effect=PermissionError, create=True):
            recorder._save(self.period())
        self.assertEqual(len(recorder.periods()), 1)
        recorder._save(self.period(start=NOON + 500, end=NOON + 600))
        self.assertEqual(len(self.file.read()), 2)

    def test_turned_off_records_nothing(self) -> None:
        recorder = LoadRecorder(self.file)
        recorder.configure(False, 90)
        for second in range(40):
            recorder.add_reading(reading(NOON + second, cpu=99))
        self.assertEqual(recorder.periods(), [])


class GpuTests(unittest.TestCase):
    def test_a_gpu_is_as_busy_as_its_busiest_engine(self) -> None:
        name = "pid_{}_luid_0x00000000_0x0000{}_phys_0_eng_{}_engtype_3D".format
        loads = gpu_counters.summarize([
            (name(10, "E914", 0), 30.0), (name(11, "E914", 0), 45.0),
            (name(10, "E914", 1), 50.0), (name(12, "AAAA", 0), 1.0), ("_Total", 99.0),
        ])
        self.assertEqual(loads[0xE914], gpu_counters.GpuLoad(75.0, 11))
        self.assertEqual(loads[0xAAAA].percent, 1.0)

    def test_an_app_counts_its_busiest_engine(self) -> None:
        name = "pid_{}_luid_0x00000000_0x0000E914_phys_0_eng_{}_engtype_3D".format
        loads = gpu_counters.process_loads(
            [(name(10, 0), 30.0), (name(10, 1), 50.0), (name(11, 0), 5.0), ("_Total", 99.0)]
        )
        self.assertEqual(loads, {10: 50.0, 11: 5.0})

    def test_processes_are_ranked_in_every_order(self) -> None:
        make = system_monitor.ProcessReading
        lists = system_monitor.rank_processes([
            make(1, "cpu", 50, 10, 1, 0.0, 5), make(2, "ram", 1, 900, 1, 0.0, 0),
            make(3, "gpu", 2, 20, 1, 80.0, 0), make(4, "io", 3, 30, 1, None, 9e6),
        ], limit=2)
        self.assertEqual([p.name for p in lists.cpu], ["cpu", "io"])
        self.assertEqual([p.name for p in lists.memory], ["ram", "io"])
        # Nobody else uses the graphics: the busiest by CPU comes next.
        self.assertEqual([p.name for p in lists.gpu], ["gpu", "cpu"])
        self.assertEqual([p.name for p in lists.io], ["io", "cpu"])


if __name__ == "__main__":
    unittest.main()

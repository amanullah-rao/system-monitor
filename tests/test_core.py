# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Amanullah

"""Checks for the parts that count, warn and recover. Run from the project folder:

    python -m unittest discover tests

They use temporary files and made-up readings only, never the user's settings.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402

import collectors  # noqa: E402
import sampler  # noqa: E402
import sensor_app  # noqa: E402
import system_monitor  # noqa: E402
import taskbar_strip  # noqa: E402
from alerts import UsageAlerts  # noqa: E402
from data_usage import DataUsageTracker  # noqa: E402

APP = QCoreApplication.instance() or QCoreApplication([])


class DataUsageTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "data_usage.json"
        self.path.write_text('{"days": {"2026-12-01": [5000, 100]}}', encoding="utf-8")

    def saved(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))["days"]

    def test_locked_file_is_never_overwritten(self) -> None:
        with mock.patch.object(Path, "read_bytes", side_effect=PermissionError):
            tracker = DataUsageTracker(self.path)
            tracker.add(7, 3)
            tracker.save()
            self.assertEqual(self.saved(), {"2026-12-01": [5000, 100]})
        tracker.save()  # readable again: both the old and the new data are kept
        self.assertEqual(self.saved()["2026-12-01"], [5000, 100])
        self.assertIn([7, 3], self.saved().values())

    def test_damaged_file_falls_back_to_the_backup(self) -> None:
        DataUsageTracker(self.path)  # a good start makes the backup
        self.path.write_bytes(b"\0" * 40)
        tracker = DataUsageTracker(self.path)
        tracker.add(1, 1)
        tracker.save()
        self.assertEqual(self.saved()["2026-12-01"], [5000, 100])
        self.assertTrue(self.path.with_suffix(".damaged").exists())

    def test_first_run_starts_empty(self) -> None:
        self.path.unlink()
        tracker = DataUsageTracker(self.path)
        tracker.add(4, 2)
        tracker.save()
        self.assertEqual(list(self.saved().values()), [[4, 2]])


def counter(sent: int, received: int) -> SimpleNamespace:
    return SimpleNamespace(bytes_sent=sent, bytes_recv=received)


class NetworkTests(unittest.TestCase):
    def totals(self, hardware: set[str]) -> collectors.NetworkTotals:
        patcher = mock.patch.object(
            collectors, "connected_hardware_adapters", return_value=frozenset(hardware)
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return collectors.NetworkTotals()

    def test_hotspot_and_vpn_are_not_counted_twice(self) -> None:
        totals = self.totals({"Ethernet"})
        totals.update({"Ethernet": counter(0, 0), "VPN": counter(0, 0)})
        moved = totals.update({"Ethernet": counter(10, 100), "VPN": counter(9, 95)})
        self.assertEqual(moved[:2], (10, 100))

    def test_a_new_adapter_does_not_add_its_past(self) -> None:
        totals = self.totals({"Ethernet", "Wi-Fi"})
        totals.update({"Ethernet": counter(0, 0)})
        moved = totals.update({"Ethernet": counter(1, 2), "Wi-Fi": counter(5000, 9000)})
        self.assertEqual(moved[:2], (1, 2))

    def test_one_chosen_adapter(self) -> None:
        totals = self.totals({"Ethernet"})
        totals.update({"Ethernet": counter(0, 0), "VPN": counter(0, 0)}, "VPN")
        moved = totals.update({"Ethernet": counter(10, 100), "VPN": counter(9, 95)}, "VPN")
        self.assertEqual(moved[:2], (9, 95))
        self.assertEqual(totals.update({"Ethernet": counter(20, 200)}, "VPN")[:2], (0, 0))

    def test_everything_counts_when_no_hardware_is_known(self) -> None:
        totals = self.totals(set())
        totals.update({"Odd": counter(0, 0), "Loopback": counter(0, 0)})
        moved = totals.update({"Odd": counter(3, 4), "Loopback": counter(50, 50)})
        self.assertEqual(moved[:2], (3, 4))

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_windows_adapter_table_can_be_read(self) -> None:
        import ctypes

        self.assertEqual(ctypes.sizeof(collectors._InterfaceRow), 1352)
        names = collectors.connected_hardware_adapters()
        self.assertLessEqual(names, set(collectors.psutil.net_if_stats()))


def reading(at: float, cpu: float = 0, drive_free: float = 50) -> SimpleNamespace:
    return SimpleNamespace(
        timestamp=at,
        processes=(),
        cpu_percent=cpu,
        memory_percent=10.0,
        memory_available_gb=8.0,
        drives=(SimpleNamespace(mount="C:\\", percent=100 - drive_free, free_gb=9.0),),
        battery_percent=None,
        data_month_received=0,
        data_month_sent=0,
    )


class AlertTests(unittest.TestCase):
    def setUp(self) -> None:
        self.alerts = UsageAlerts()
        self.shown: list[str] = []
        self.alerts.alert.connect(lambda title, _text: self.shown.append(title))

    def test_sustained_cpu_alerts_once(self) -> None:
        for second in range(0, 120):
            self.alerts.check(reading(1000 + second, cpu=99))
        self.assertEqual(len(self.shown), 1)

    def test_sleep_does_not_count_as_busy_time(self) -> None:
        self.alerts.check(reading(1000, cpu=99))
        self.alerts.check(reading(1000 + 8 * 3600, cpu=99))
        self.assertEqual(self.shown, [])

    def test_drive_near_the_level_alerts_once(self) -> None:
        for step in range(20):
            self.alerts.check(reading(1000 + step, drive_free=9.9 if step % 2 else 10.0))
        self.assertEqual(len(self.shown), 1)

    def test_drive_alerts_again_after_recovering(self) -> None:
        for step, free in enumerate((9, 13, 9)):
            self.alerts.check(reading(1000 + step, drive_free=free))
        self.assertEqual(len(self.shown), 2)


class SensorTests(unittest.TestCase):
    def test_blocked_powershell_does_not_stop_the_readings(self) -> None:
        for failure in (PermissionError(13, "blocked"), subprocess.TimeoutExpired("x", 5)):
            with mock.patch.object(system_monitor.subprocess, "run", side_effect=failure):
                names, problem = system_monitor.GpuCollector._detect_windows_adapters()
            self.assertEqual(names, ())
            self.assertTrue(problem)

    def test_sampler_tries_setup_again(self) -> None:
        attempts = []

        def fail():
            attempts.append(1)
            raise OSError("not yet")

        thread = sampler.SamplerThread()
        errors: list[str] = []
        thread.sample_failed.connect(errors.append, Qt.ConnectionType.DirectConnection)
        with (
            mock.patch.object(sampler, "SystemMonitor", side_effect=fail),
            mock.patch.object(sampler, "SETUP_RETRY_SECONDS", 0.02),
        ):
            thread.start()
            deadline = time.monotonic() + 5
            while len(attempts) < 3 and time.monotonic() < deadline:
                time.sleep(0.01)
            thread.stop()
        self.assertGreaterEqual(len(attempts), 3)

    def test_watchdog_retries_a_failed_first_launch(self) -> None:
        with mock.patch.object(sensor_app, "task_exists", return_value=True):
            launcher = sensor_app.SensorAppLauncher()
        with (
            mock.patch.object(sensor_app, "read_helper_output", return_value=None),
            mock.patch.object(launcher, "start") as start,
        ):
            launcher.restart_if_stopped()
        start.assert_called_once()

    def test_programs_are_started_by_full_path(self) -> None:
        for path in (sensor_app.POWERSHELL, sensor_app.SCHTASKS):
            self.assertTrue(os.path.isabs(path))
        root = Path(__file__).resolve().parent.parent
        install = (root / "sensor_install.ps1").read_text(encoding="utf-8-sig")
        self.assertNotIn("--headless powershell.exe", install)
        setup = (root / "installer" / "SystemMonitor.iss").read_text(encoding="utf-8-sig")
        self.assertNotIn('Filename: "powershell.exe"', setup)


class FullScreenTests(unittest.TestCase):
    """A video on one screen while the user clicks on another."""

    LEFT, RIGHT = (0, 0, 1920, 1080), (1920, 0, 3840, 1080)
    VIDEO, OTHER = 10, 20

    def check(self, *, active: int, visible: bool = True, cloaked: bool = False,
              active_on: tuple = RIGHT) -> bool:
        def rect(values):
            return taskbar_strip.wintypes.RECT(*values)

        def window_rect(_hwnd, pointer):
            pointer._obj.left, pointer._obj.top, pointer._obj.right, pointer._obj.bottom = self.LEFT
            return True

        api = mock.Mock()
        api.GetWindowRect.side_effect = window_rect
        api.IsWindowVisible.return_value = visible
        api.IsIconic.return_value = False
        api.GetForegroundWindow.return_value = active
        with (
            mock.patch.object(taskbar_strip, "_user32", api),
            mock.patch.object(taskbar_strip, "_is_cloaked", return_value=cloaked),
            mock.patch.object(
                taskbar_strip, "_monitor_info",
                return_value=SimpleNamespace(rcMonitor=rect(active_on)),
            ),
        ):
            return taskbar_strip.still_full_screen(self.VIDEO, rect(self.LEFT))

    def test_stays_hidden_when_another_screen_is_clicked(self) -> None:
        self.assertTrue(self.check(active=self.OTHER))

    def test_comes_back_for_a_window_on_the_same_screen(self) -> None:
        self.assertFalse(self.check(active=self.OTHER, active_on=self.LEFT))

    def test_comes_back_when_the_video_closes(self) -> None:
        self.assertFalse(self.check(active=self.OTHER, visible=False))
        self.assertFalse(self.check(active=self.OTHER, cloaked=True))


if __name__ == "__main__":
    unittest.main()

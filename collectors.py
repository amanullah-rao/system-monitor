# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Amanullah

"""Smaller readings: drives, per-adapter network speed and battery power."""

import ctypes
import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass

import psutil

from sensor_app import POWERSHELL, SESSION_ENDING

NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


@dataclass(frozen=True)
class DriveReading:
    mount: str  # such as "C:\\"
    label: str  # the volume name; may be empty
    total_gb: float
    used_gb: float
    free_gb: float
    percent: float


@dataclass(frozen=True)
class AdapterReading:
    name: str
    sent_mbps: float
    received_mbps: float


def _volume_label(mount: str) -> str:
    if os.name != "nt":
        return ""
    name = ctypes.create_unicode_buffer(261)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(
        ctypes.c_wchar_p(mount), name, len(name), None, None, None, None, 0
    )
    return name.value if ok else ""


class DriveCollector:
    """Every fixed and removable drive, looked up every few seconds.

    Drive space barely changes, and waking a sleeping disk for it twice a
    second would be wasteful.
    """

    INTERVAL_SECONDS = 5

    def __init__(self) -> None:
        self._drives: tuple[DriveReading, ...] = ()
        self._last = -float("inf")
        self._labels: dict[str, str] = {}

    def read(self) -> tuple[DriveReading, ...]:
        if time.monotonic() - self._last < self.INTERVAL_SECONDS:
            return self._drives
        self._last = time.monotonic()
        drives = []
        try:
            partitions = psutil.disk_partitions(all=False)
        except (OSError, RuntimeError):
            return self._drives
        for partition in partitions:
            options = partition.opts.lower()
            if "cdrom" in options or not ("fixed" in options or "removable" in options):
                continue
            try:
                usage = psutil.disk_usage(partition.mountpoint)
            except OSError:  # an empty card reader, or a drive that went away
                continue
            if usage.total <= 0:
                continue
            if partition.mountpoint not in self._labels:
                self._labels[partition.mountpoint] = _volume_label(partition.mountpoint)
            drives.append(
                DriveReading(
                    mount=partition.mountpoint,
                    label=self._labels[partition.mountpoint],
                    total_gb=usage.total / 1024**3,
                    used_gb=usage.used / 1024**3,
                    free_gb=usage.free / 1024**3,
                    percent=float(usage.percent),
                )
            )
        self._drives = tuple(drives)
        return self._drives


class _InterfaceRow(ctypes.Structure):
    # Windows' MIB_IF_ROW2.
    _fields_ = [
        ("InterfaceLuid", ctypes.c_uint64),
        ("InterfaceIndex", ctypes.c_uint32),
        ("InterfaceGuid", ctypes.c_byte * 16),
        ("Alias", ctypes.c_wchar * 257),
        ("Description", ctypes.c_wchar * 257),
        ("PhysicalAddressLength", ctypes.c_uint32),
        ("PhysicalAddress", ctypes.c_ubyte * 32),
        ("PermanentPhysicalAddress", ctypes.c_ubyte * 32),
        ("Mtu", ctypes.c_uint32),
        ("Type", ctypes.c_uint32),
        ("TunnelType", ctypes.c_uint32),
        ("MediaType", ctypes.c_uint32),
        ("PhysicalMediumType", ctypes.c_uint32),
        ("AccessType", ctypes.c_uint32),
        ("DirectionType", ctypes.c_uint32),
        ("Flags", ctypes.c_ubyte),  # bit 0: HardwareInterface
        ("OperStatus", ctypes.c_uint32),
        ("AdminStatus", ctypes.c_uint32),
        ("MediaConnectState", ctypes.c_uint32),
        ("NetworkGuid", ctypes.c_byte * 16),
        ("ConnectionType", ctypes.c_uint32),
        ("TransmitLinkSpeed", ctypes.c_uint64),
        ("ReceiveLinkSpeed", ctypes.c_uint64),
        ("Counters", ctypes.c_uint64 * 18),
    ]


class _InterfaceTable(ctypes.Structure):
    # Windows' MIB_IF_TABLE2; the rows follow on from the first one.
    _fields_ = [("NumEntries", ctypes.c_uint32), ("Table", _InterfaceRow * 1)]


def connected_hardware_adapters() -> frozenset[str]:
    """Names of the connected adapters that are real hardware (Wi-Fi, Ethernet, …).

    A VPN, Mobile Hotspot or virtual switch passes its traffic on through one
    of these, so adding its own adapter would count the same data twice.
    Empty when Windows can't say.
    """
    if os.name != "nt":
        return frozenset()
    if_oper_status_up = 1
    api = ctypes.windll.iphlpapi
    table = ctypes.POINTER(_InterfaceTable)()
    if api.GetIfTable2(ctypes.byref(table)) != 0:
        return frozenset()
    try:
        count = table.contents.NumEntries
        start = ctypes.addressof(table.contents) + _InterfaceTable.Table.offset
        rows = (_InterfaceRow * count).from_address(start)
        return frozenset(
            row.Alias for row in rows if row.Flags & 1 and row.OperStatus == if_oper_status_up
        )
    finally:
        api.FreeMibTable.argtypes = [ctypes.c_void_p]
        api.FreeMibTable(table)


def is_loopback(name: str) -> bool:
    return name.lower().startswith("loopback") or name.lower() == "lo"


class NetworkTotals:
    """Bytes moved between samples, by one adapter or by the whole PC."""

    HARDWARE_CHECK_SECONDS = 10

    def __init__(self) -> None:
        self._previous: dict[str, tuple[int, int]] = {}
        self._hardware: frozenset[str] = frozenset()
        self._hardware_checked = -float("inf")

    def counted(self, counters: dict, adapter: str = "") -> list[str]:
        """The adapters whose traffic is added up."""
        if adapter:
            return [adapter] if adapter in counters else []
        if time.monotonic() - self._hardware_checked >= self.HARDWARE_CHECK_SECONDS:
            self._hardware = connected_hardware_adapters()
            self._hardware_checked = time.monotonic()
        names = [name for name in counters if name in self._hardware]
        # Nothing recognised (an unusual setup): better to count everything.
        return names or [name for name in counters if not is_loopback(name)]

    def update(self, counters: dict | None, adapter: str = "") -> tuple[int, int, int, int]:
        """(sent, received) since the last call, and since Windows started.

        Differences are taken per adapter, so one that has just appeared
        doesn't add everything it carried before.
        """
        if counters is None:
            self._previous = {}
            return 0, 0, 0, 0
        sent = received = total_sent = total_received = 0
        for name in self.counted(counters, adapter):
            now = counters[name]
            total_sent += now.bytes_sent
            total_received += now.bytes_recv
            before = self._previous.get(name)
            if before is not None:
                sent += max(0, now.bytes_sent - before[0])
                received += max(0, now.bytes_recv - before[1])
        self._previous = {
            name: (counter.bytes_sent, counter.bytes_recv)
            for name, counter in counters.items()
        }
        return sent, received, total_sent, total_received


def read_network_counters() -> dict | None:
    """Bytes per adapter since it was connected, or None if they can't be read."""
    try:
        # Windows' counters are 64-bit, so psutil's wrap-around correction isn't
        # needed; it would add an adapter's old total when its counters restart.
        return psutil.net_io_counters(pernic=True, nowrap=False)
    except (OSError, RuntimeError):
        return None


class AdapterRates:
    """Download and upload speed of each connected network adapter."""

    LIMIT = 4
    # Skips virtual adapters that have never carried anything.
    MIN_TOTAL_BYTES = 1_000_000

    def __init__(self) -> None:
        self._previous: dict[str, tuple[int, int]] = {}
        self._previous_time = time.monotonic()
        self._up: dict[str, bool] = {}
        self._up_checked = -float("inf")

    def _connected(self) -> dict[str, bool]:
        # Link state rarely changes, and this call is slower than the counters.
        if time.monotonic() - self._up_checked >= 5:
            try:
                self._up = {name: stat.isup for name, stat in psutil.net_if_stats().items()}
            except (OSError, RuntimeError):
                pass
            self._up_checked = time.monotonic()
        return self._up

    def read(self, counters: dict | None) -> tuple[AdapterReading, ...]:
        if counters is None:
            return ()
        now = time.monotonic()
        elapsed = max(now - self._previous_time, 0.001)
        up = self._connected()
        found = []
        current = {}
        for name, counter in counters.items():
            current[name] = (counter.bytes_sent, counter.bytes_recv)
            if is_loopback(name):
                continue
            previous = self._previous.get(name)
            if previous is None or not up.get(name, False):
                continue
            sent = max(0, counter.bytes_sent - previous[0])
            received = max(0, counter.bytes_recv - previous[1])
            total = counter.bytes_sent + counter.bytes_recv
            if sent + received == 0 and total < self.MIN_TOTAL_BYTES:
                continue
            found.append(
                AdapterReading(
                    name=name,
                    sent_mbps=sent * 8 / elapsed / 1_000_000,
                    received_mbps=received * 8 / elapsed / 1_000_000,
                )
            )
        self._previous = current
        self._previous_time = now
        found.sort(key=lambda a: a.sent_mbps + a.received_mbps, reverse=True)
        return tuple(found[: self.LIMIT])


UNKNOWN_RATE = 0x80000000  # what Windows reports when the battery can't say


def parse_battery_status(text: str) -> float | None:
    """Watts from Windows' BatteryStatus: positive charging, negative discharging."""
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return None
    if isinstance(data, list):
        data = data[0] if data else None
    if not isinstance(data, dict):
        return None

    def milliwatts(key: str) -> float | None:
        try:
            value = float(data.get(key))
        except (TypeError, ValueError):
            return None
        return value if 0 < value < UNKNOWN_RATE else None

    charge, discharge = milliwatts("ChargeRate"), milliwatts("DischargeRate")
    if data.get("Charging") and charge is not None:
        return charge / 1000
    if data.get("Discharging") and discharge is not None:
        return -discharge / 1000
    return None


class BatteryCollector:
    """Charging or discharging power, which psutil doesn't report.

    Windows exposes it through WMI on many laptops; it's read every few
    seconds on a background thread, and stays None where it isn't available.
    """

    INTERVAL_SECONDS = 10
    COMMAND = (
        "$s = Get-CimInstance -Namespace root/wmi -ClassName BatteryStatus "
        "-ErrorAction Stop | Select-Object -First 1 ChargeRate, DischargeRate, "
        "Charging, Discharging; ConvertTo-Json -InputObject $s -Compress"
    )

    def __init__(self) -> None:
        self._power: float | None = None
        self._last = -float("inf")
        self._running = False
        self._lock = threading.Lock()

    def read(self, has_battery: bool) -> float | None:
        if not has_battery or os.name != "nt":
            return None
        with self._lock:
            due = time.monotonic() - self._last >= self.INTERVAL_SECONDS
            if due and not self._running and not SESSION_ENDING.is_set():
                self._running = True
                self._last = time.monotonic()
                threading.Thread(target=self._poll, daemon=True).start()
            return self._power

    def _poll(self) -> None:
        power = None
        try:
            result = subprocess.run(
                [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", self.COMMAND],
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=NO_WINDOW,
            )
            power = parse_battery_status(result.stdout)
        except (OSError, subprocess.SubprocessError):
            pass
        finally:
            with self._lock:
                self._power = power
                self._running = False


def battery_seconds_left(battery) -> float | None:
    """Time left on battery in seconds; None while plugged in or unknown."""
    if battery is None or battery.power_plugged:
        return None
    seconds = battery.secsleft
    return float(seconds) if isinstance(seconds, (int, float)) and seconds >= 0 else None

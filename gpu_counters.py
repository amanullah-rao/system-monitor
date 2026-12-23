# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Amanullah

"""GPU usage from Windows' own "GPU Engine" counters, as Task Manager shows it.

They work for Intel, AMD and NVIDIA graphics (Windows 10 1709 or newer) and need
no administrator rights. Each counter is one engine (3D, video decode, …) used by
one process; a GPU is as busy as its busiest engine.
"""

import ctypes
import os
import re
import time
from dataclasses import dataclass

COUNTER_PATH = r"\GPU Engine(*)\Utilization Percentage"
INSTANCE = re.compile(
    r"pid_(\d+)_luid_0x([0-9a-f]+)_0x([0-9a-f]+)_phys_(\d+)_eng_(\d+)", re.IGNORECASE
)
PDH_FMT_DOUBLE = 0x00000200
PDH_FMT_NOCAP100 = 0x00008000
PDH_MORE_DATA = 0x800007D2
PDH_VALID_STATUS = (0, 1)  # PDH_CSTATUS_VALID_DATA, PDH_CSTATUS_NEW_DATA


@dataclass(frozen=True)
class GpuLoad:
    percent: float
    top_pid: int  # the process using the busiest engine most


class _CounterValue(ctypes.Structure):
    _fields_ = [("CStatus", ctypes.c_ulong), ("doubleValue", ctypes.c_double)]


class _CounterItem(ctypes.Structure):
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _CounterValue)]


def summarize(values: list[tuple[str, float]]) -> dict[int, GpuLoad]:
    """GPU load by adapter LUID, from (counter instance, percent) pairs."""
    engines: dict[tuple[int, str, str], dict[int, float]] = {}
    for instance, percent in values:
        match = INSTANCE.match(instance)
        if match is None:
            continue
        pid, high, low, physical, engine = match.groups()
        luid = int(high, 16) << 32 | int(low, 16)
        users = engines.setdefault((luid, physical, engine), {})
        users[int(pid)] = users.get(int(pid), 0.0) + percent
    loads: dict[int, GpuLoad] = {}
    for (luid, _physical, _engine), users in engines.items():
        total = min(100.0, sum(users.values()))
        if luid not in loads or total > loads[luid].percent:
            loads[luid] = GpuLoad(total, max(users, key=users.get))
    return loads


def process_loads(values: list[tuple[str, float]]) -> dict[int, float]:
    """GPU use by process ID: its busiest engine, as in Task Manager."""
    engines: dict[tuple[int, str], float] = {}
    for instance, percent in values:
        match = INSTANCE.match(instance)
        if match is not None:
            # The process, then the engine it used.
            key = (int(match[1]), match[0].split("_", 2)[2].lower())
            engines[key] = engines.get(key, 0.0) + percent
    loads: dict[int, float] = {}
    for (pid, _engine), percent in engines.items():
        loads[pid] = max(loads.get(pid, 0.0), min(100.0, percent))
    return loads


def adapter_names() -> dict[int, str]:
    """Graphics adapter names by LUID, as DirectX records them in the registry."""
    if os.name != "nt":
        return {}
    import winreg

    found: dict[int, tuple[int, str]] = {}
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\DirectX")
    except OSError:
        return {}
    with root:
        for index in range(winreg.QueryInfoKey(root)[0]):
            try:
                with winreg.OpenKey(root, winreg.EnumKey(root, index)) as key:
                    luid = int(winreg.QueryValueEx(key, "AdapterLuid")[0])
                    name = str(winreg.QueryValueEx(key, "Description")[0])
                    try:
                        seen = int(winreg.QueryValueEx(key, "LastSeen")[0])
                    except (OSError, TypeError, ValueError):
                        seen = 0
            except (OSError, TypeError, ValueError):
                continue
            # Entries from earlier starts of Windows can share a LUID.
            if luid not in found or seen > found[luid][0]:
                found[luid] = (seen, name)
    return {luid: name for luid, (_seen, name) in found.items()}


class GpuEngineCounters:
    """Reads the counters at most once a second; empty where there are none."""

    INTERVAL_SECONDS = 0.9
    NAMES_SECONDS = 30

    def __init__(self) -> None:
        self._query = ctypes.c_void_p()
        self._counter = ctypes.c_void_p()
        self._loads: dict[str, GpuLoad] = {}
        self.by_process: dict[int, float] = {}
        self._last = -float("inf")
        self._names: dict[int, str] = {}
        self._names_read = -float("inf")
        self._pdh = None
        if os.name != "nt":
            return
        try:
            pdh = ctypes.windll.pdh
            for function in (
                "PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData",
                "PdhGetFormattedCounterArrayW", "PdhCloseQuery",
            ):
                getattr(pdh, function).restype = ctypes.c_ulong
            pdh.PdhAddEnglishCounterW.argtypes = [
                ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_size_t, ctypes.c_void_p,
            ]
            pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
            pdh.PdhCloseQuery.argtypes = [ctypes.c_void_p]
            pdh.PdhGetFormattedCounterArrayW.argtypes = [
                ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p,
                ctypes.c_void_p,
            ]
            if pdh.PdhOpenQueryW(None, None, ctypes.byref(self._query)) != 0:
                return
            if pdh.PdhAddEnglishCounterW(
                self._query, COUNTER_PATH, 0, ctypes.byref(self._counter)
            ) != 0:
                pdh.PdhCloseQuery(self._query)
                return
        except (OSError, AttributeError):
            return
        self._pdh = pdh
        # Usage is measured between two collections; this is the first.
        pdh.PdhCollectQueryData(self._query)
        self._last = time.monotonic()

    @property
    def available(self) -> bool:
        return self._pdh is not None

    def _values(self) -> list[tuple[str, float]]:
        size, count = ctypes.c_ulong(0), ctypes.c_ulong(0)
        flags = PDH_FMT_DOUBLE | PDH_FMT_NOCAP100
        read = self._pdh.PdhGetFormattedCounterArrayW
        status = read(self._counter, flags, ctypes.byref(size), ctypes.byref(count), None)
        if status != PDH_MORE_DATA:
            return []
        buffer = ctypes.create_string_buffer(size.value)
        if read(self._counter, flags, ctypes.byref(size), ctypes.byref(count), buffer) != 0:
            return []
        items = ctypes.cast(buffer, ctypes.POINTER(_CounterItem))
        return [
            (items[index].szName, items[index].FmtValue.doubleValue)
            for index in range(count.value)
            if items[index].FmtValue.CStatus in PDH_VALID_STATUS
        ]

    def read(self) -> dict[str, GpuLoad]:
        """Load by adapter name."""
        now = time.monotonic()
        if self._pdh is None or now - self._last < self.INTERVAL_SECONDS:
            return self._loads
        self._last = now
        if self._pdh.PdhCollectQueryData(self._query) != 0:
            self._loads = {}
            self.by_process = {}
            return self._loads
        values = self._values()
        self.by_process = process_loads(values)
        by_luid = summarize(values)
        # LUIDs change when a driver restarts, so look unknown ones up again.
        if by_luid.keys() - self._names.keys() and now - self._names_read >= self.NAMES_SECONDS:
            self._names = adapter_names()
            self._names_read = now
        loads: dict[str, GpuLoad] = {}
        for luid, load in by_luid.items():
            name = self._names.get(luid)
            # One card can appear twice, for example through a virtual display.
            if name and (name not in loads or load.percent > loads[name].percent):
                loads[name] = load
        self._loads = loads
        return loads

    def close(self) -> None:
        if self._pdh is not None:
            self._pdh.PdhCloseQuery(self._query)
            self._pdh = None
        self._loads = {}

"""Host and Raspberry Pi 5 hardware health telemetry."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any


def read_cpu_temp_c() -> float | None:
    try:
        raw = Path("/sys/class/thermal/thermal_zone0/temp").read_text(encoding="utf-8").strip()
        return round(float(raw) / 1000.0, 1)
    except OSError:
        pass
    try:
        out = subprocess.check_output(["vcgencmd", "measure_temp"], text=True, timeout=1.5)
        m = re.search(r"([0-9.]+)", out)
        if m:
            return round(float(m.group(1)), 1)
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        pass
    return None


def read_throttled_hex() -> str | None:
    try:
        out = subprocess.check_output(["vcgencmd", "get_throttled"], text=True, timeout=1.5)
        m = re.search(r"(0x[0-9a-fA-F]+)", out)
        return m.group(1) if m else None
    except (FileNotFoundError, subprocess.SubprocessError, OSError):
        return None


def read_memory_mb() -> dict[str, float]:
    info: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0].endswith(":"):
                info[parts[0][:-1]] = int(parts[1])
    except OSError:
        return {}
    total = info.get("MemTotal", 0) / 1024.0
    avail = info.get("MemAvailable", 0) / 1024.0
    used = max(0.0, total - avail)
    return {
        "total_mb": round(total, 1),
        "used_mb": round(used, 1),
        "available_mb": round(avail, 1),
    }


def read_disk_gb(path: str | Path = "/") -> dict[str, float]:
    p = Path(path)
    target = p if p.exists() else Path("/")
    usage = shutil.disk_usage(target)
    gb = 1024**3
    return {
        "total_gb": round(usage.total / gb, 2),
        "used_gb": round(usage.used / gb, 2),
        "free_gb": round(usage.free / gb, 2),
    }


def collect_host_health(spool_path: str | Path = "/") -> dict[str, Any]:
    try:
        load1, load5, load15 = os.getloadavg()
        load = [round(load1, 2), round(load5, 2), round(load15, 2)]
    except OSError:
        load = []
    return {
        "cpu_temp_c": read_cpu_temp_c(),
        "throttled": read_throttled_hex(),
        "load_avg": load,
        "memory": read_memory_mb(),
        "disk_root": read_disk_gb("/"),
        "disk_spool": read_disk_gb(spool_path),
    }

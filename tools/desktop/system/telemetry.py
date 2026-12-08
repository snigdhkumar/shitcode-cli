"""System Performance & Hardware Resource Diagnostics.
Provides structured CPU, RAM, disk, and process telemetry with Windows ctypes fallback.
"""

from __future__ import annotations

import ctypes
import logging
import os
import shutil
from typing import Any, Dict, List

logger = logging.getLogger("shitcode.tools.desktop.system.telemetry")


def _windows_ctypes_metrics() -> Dict[str, Any]:
    """Pure-ctypes Windows metrics fallback when psutil native .pyd is unavailable."""
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    mem = MEMORYSTATUSEX()
    mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem))

    total_gb = round(mem.ullTotalPhys / (1024**3), 1)
    avail_gb = round(mem.ullAvailPhys / (1024**3), 1)
    mem_pct = float(mem.dwMemoryLoad)

    du = shutil.disk_usage("C:\\")
    disk_info = {
        "drive": "C:\\",
        "total_gb": round(du.total / (1024**3), 1),
        "free_gb": round(du.free / (1024**3), 1),
        "percent_used": round(((du.total - du.free) / du.total) * 100, 1) if du.total else 0.0,
    }
    cpu_count = os.cpu_count() or 1
    return {
        "success": True,
        "ok": True,
        "os": os.name,
        "cpu": {"percent": None, "cores": cpu_count},
        "ram": {"total_gb": total_gb, "available_gb": avail_gb, "percent_used": mem_pct},
        "disk": disk_info,
        "top_memory_processes": [],
        "message": f"System status: {cpu_count} CPU cores, RAM {mem_pct}% used ({avail_gb} GB free).",
    }


def get_system_metrics() -> Dict[str, Any]:
    """Retrieve structured operating system health, load, memory, and top active processes."""
    try:
        try:
            import psutil
        except Exception as imp_err:
            if os.name == "nt":
                return _windows_ctypes_metrics()
            raise imp_err

        vm = psutil.virtual_memory()
        cpu_pct = psutil.cpu_percent(interval=0.05)
        cpu_count = psutil.cpu_count(logical=True)

        disk_info: Dict[str, Any] = {}
        try:
            target_path = "C:\\" if os.name == "nt" else "/"
            du = psutil.disk_usage(target_path)
            disk_info = {
                "drive": target_path,
                "total_gb": round(du.total / (1024**3), 1),
                "free_gb": round(du.free / (1024**3), 1),
                "percent_used": du.percent,
            }
        except Exception as disk_err:
            disk_info = {"notice": str(disk_err)}

        top_procs: List[Dict[str, Any]] = []
        try:
            for p in sorted(
                psutil.process_iter(['pid', 'name', 'memory_info', 'cpu_percent']),
                key=lambda x: (x.info.get('memory_info').rss if x.info.get('memory_info') else 0),
                reverse=True,
            )[:6]:
                rss = p.info.get('memory_info').rss if p.info.get('memory_info') else 0
                top_procs.append({
                    "pid": p.info['pid'],
                    "name": p.info['name'],
                    "mem_mb": round(rss / (1024**2), 1),
                })
        except Exception:
            pass

        return {
            "success": True,
            "ok": True,
            "os": os.name,
            "cpu": {
                "percent": cpu_pct,
                "cores": cpu_count,
            },
            "ram": {
                "total_gb": round(vm.total / (1024**3), 1),
                "available_gb": round(vm.available / (1024**3), 1),
                "percent_used": vm.percent,
            },
            "disk": disk_info,
            "top_memory_processes": top_procs,
            "message": f"System status: CPU {cpu_pct}%, RAM {vm.percent}% used ({round(vm.available / (1024**3), 1)} GB free).",
        }
    except Exception as e:
        if os.name == "nt":
            try:
                return _windows_ctypes_metrics()
            except Exception:
                pass
        return {"success": False, "ok": False, "error": f"Failed to retrieve system diagnostics: {e}"}


async def system_info() -> Dict[str, Any]:
    """Async wrapper tool for system diagnostics (offloaded to worker thread)."""
    import asyncio
    return await asyncio.to_thread(get_system_metrics)

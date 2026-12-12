"""Read-only listing of mounted volumes."""
from __future__ import annotations

import os
import shutil

WINDOWS_TYPES = {2: "removable", 3: "fixed", 4: "network", 5: "optical", 6: "ramdisk"}


def _windows_volumes():
    import ctypes

    kernel = ctypes.windll.kernel32
    mask = kernel.GetLogicalDrives()
    for index in range(26):
        if mask & (1 << index):
            root = f"{chr(65 + index)}:\\"
            name = ctypes.create_unicode_buffer(64)
            kernel.GetVolumeInformationW(root, None, 0, None, None, None, name, 64)
            yield root, WINDOWS_TYPES.get(kernel.GetDriveTypeW(root), "unknown"), name.value


def _posix_volumes():
    try:
        with open("/proc/mounts", encoding="utf-8") as mounts:
            rows = [line.split() for line in mounts]
    except OSError:
        rows = [["/", "/", ""]]
    seen = set()
    for row in rows:
        device, root, filesystem = row[0], row[1].replace("\\040", " "), row[2]
        if (device.startswith("/") and root not in seen) or root == "/":
            seen.add(root)
            yield root, "unknown", filesystem


def list_drives() -> list[dict]:
    result = []
    for root, kind, filesystem in (_windows_volumes() if os.name == "nt" else _posix_volumes()):
        try:
            usage = shutil.disk_usage(root)
        except OSError:
            continue  # empty card reader or disconnected share
        result.append({"path": root, "type": kind, "filesystem": filesystem,
                       "total_bytes": usage.total, "free_bytes": usage.free})
    return result

"""Measure how much data a drive really keeps, using only its free space.

  write  E:\\   fill free space with patterned test files
  (eject and reconnect the drive so reads cannot come from any cache)
  verify E:\\   read the files back and count good and bad bytes
  clean  E:\\   delete the test files

Existing files are never opened for writing. A counterfeit drive that reports
more space than it has can still damage its own file system while being filled,
so back up anything important first.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import mmap
import os
import shutil
import time
from pathlib import Path

FOLDER = "jpusd-capacity-test"
MANIFEST = "manifest.json"
BLOCK = 1 << 20
BLOCKS_PER_FILE = 256  # 256 MiB files stay under the FAT32 size limit
MANIFEST_SIZE = 4096
FULL = "drive full"


def pattern(file_no: int, block_no: int, size: int) -> bytes:
    """Unique per position, so wrapped-around writes on fake drives are caught."""
    return hashlib.shake_256(f"jpusd:{file_no}:{block_no}".encode()).digest(size)


def write(root, limit=None, block=BLOCK, per_file=BLOCKS_PER_FILE, progress=None, cancel=None) -> dict:
    folder = Path(root) / FOLDER
    usage = shutil.disk_usage(root)
    folder.mkdir(exist_ok=False)  # never mix with an earlier run
    total, file_no, stopped = 0, 0, None
    info = {"written_bytes": None, "stopped": "interrupted", "block": block, "per_file": per_file,
            "total_bytes": usage.total, "used_before_bytes": usage.total - usage.free}
    # Claim the record's space now: once the drive is full there is no room to create it.
    _save_manifest(folder, info, create=True)
    started = time.monotonic()
    while stopped is None:
        try:
            with open(folder / f"{file_no:06d}.bin", "xb", buffering=0) as out:
                for block_no in range(per_file):
                    if cancel is not None and cancel.is_set():
                        stopped = "cancelled"
                        break
                    size = block if limit is None else min(block, limit - total)
                    if size <= 0:
                        stopped = "limit reached"
                        break
                    written = out.write(pattern(file_no, block_no, size))
                    total += written
                    if progress:
                        progress(total)
                    if written < size:
                        stopped = FULL
                        break
                os.fsync(out.fileno())
        except OSError as exc:
            stopped = FULL if exc.errno == errno.ENOSPC else f"write error: {exc}"
        file_no += 1
    result = {**info, "written_bytes": total, "stopped": stopped,
              "write_bytes_per_second": int(total / max(time.monotonic() - started, 1e-6))}
    try:
        _save_manifest(folder, result)
        result["manifest_saved"] = True
    except OSError:
        result["manifest_saved"] = False
    return result


def _save_manifest(folder, data, create=False) -> None:
    """Fixed-size record, rewritten in place so it never needs new space."""
    with open(folder / MANIFEST, "xb" if create else "r+b") as out:
        out.write(json.dumps(data).encode().ljust(MANIFEST_SIZE))
        out.flush()
        os.fsync(out.fileno())


def read_manifest(root) -> dict:
    try:
        data = json.loads((Path(root) / FOLDER / MANIFEST).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _windows_blocks(path, block):
    """Read with FILE_FLAG_NO_BUFFERING so the data must come from the device."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW(str(path), 0x80000000, 0x1, None, 3, 0x20000000 | 0x08000000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        with mmap.mmap(-1, block) as buffer:  # page-aligned, as unbuffered reads require
            anchor = ctypes.c_char.from_buffer(buffer)
            try:
                count = wintypes.DWORD()
                while True:
                    if not kernel.ReadFile(handle, ctypes.addressof(anchor), block, ctypes.byref(count), None):
                        raise ctypes.WinError(ctypes.get_last_error())
                    if not count.value:
                        return
                    yield buffer[:count.value]
            finally:
                del anchor
    finally:
        kernel.CloseHandle(handle)


def cache_bypass_available(block=BLOCK) -> bool:
    if os.name == "nt":
        return block % 4096 == 0
    return hasattr(os, "posix_fadvise")


def read_blocks(path, block):
    if os.name == "nt" and cache_bypass_available(block):
        yield from _windows_blocks(path, block)
        return
    with open(path, "rb", buffering=0) as stream:
        if hasattr(os, "posix_fadvise"):
            os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        while data := stream.read(block):
            yield data


def verify(root, expect=None, block=None, progress=None, cancel=None, manifest=None) -> dict:
    folder = Path(root) / FOLDER
    if not folder.is_dir():
        raise FileNotFoundError(f"No test data in {root}. Run write first.")
    manifest = manifest or read_manifest(root)
    block = block or manifest.get("block") or BLOCK
    expect = expect if expect is not None else manifest.get("written_bytes")
    per_file = manifest.get("per_file") or BLOCKS_PER_FILE
    good = bad = aliased = 0
    first_bad = origins = None
    cancelled = False
    started = time.monotonic()
    files = sorted(folder.glob("[0-9]" * 6 + ".bin"))
    for path in files:
        file_no, block_no, position = int(path.stem), 0, 0
        try:
            for data in read_blocks(path, block):
                if cancel is not None and cancel.is_set():
                    cancelled = True
                    break
                if data == pattern(file_no, block_no, len(data)):
                    good += len(data)
                else:
                    bad += len(data)
                    if first_bad is None:
                        first_bad = (file_no * per_file + block_no) * block
                    if origins is None:  # only built for drives that already failed
                        origins = {pattern(f, b, 32): (f, b)
                                   for f in range(len(files)) for b in range(per_file)}
                    origin = origins.get(bytes(data[:32]))
                    if origin and origin != (file_no, block_no):
                        aliased += len(data)
                block_no += 1
                position += len(data)
                if progress:
                    progress(good + bad)
        except OSError:
            try:
                bad += max(path.stat().st_size - position, 0)
            except OSError:
                pass  # the file is gone; it is counted as missing below
            if first_bad is None:
                first_bad = file_no * per_file * block + position
        if cancelled:
            break
    missing = max(expect - good - bad, 0) if expect and not cancelled else 0
    write_failed = str(manifest.get("stopped", "")).startswith(("write error", "interrupted"))
    passed = good > 0 and not bad and not missing and not cancelled and not write_failed
    result = {"good_bytes": good, "bad_bytes": bad, "missing_bytes": missing, "aliased_bytes": aliased,
              "first_bad_offset": first_bad, "passed": passed, "cache_bypassed": cache_bypass_available(block),
              "read_bytes_per_second": int((good + bad) / max(time.monotonic() - started, 1e-6))}
    result.update(verdict(result, manifest, cancelled))
    return result


def verdict(result, manifest, cancelled=False) -> dict:
    """Turn raw counts into a plain answer about the drive's capacity."""
    total, used = manifest.get("total_bytes"), manifest.get("used_before_bytes")
    proven = None if used is None else used + result["good_bytes"]
    out = {"advertised_bytes": total, "proven_bytes": proven}
    if cancelled:
        out["verdict"] = "cancelled"
    elif result["bad_bytes"] or result["missing_bytes"]:
        out["verdict"] = "failed: the drive did not keep all data (counterfeit or failing)"
    elif not result["passed"]:
        out["verdict"] = "inconclusive: the write stage did not finish cleanly"
    elif manifest.get("stopped") == FULL:
        out["verdict"] = "passed: all free space holds data"
    else:
        out["verdict"] = "partial: only part of the free space was tested"
    return out


def clean(root) -> dict:
    folder = Path(root) / FOLDER
    removed = 0
    if folder.is_dir():
        for path in folder.glob("[0-9]" * 6 + ".bin"):
            path.unlink()
            removed += 1
        (folder / MANIFEST).unlink(missing_ok=True)
        if not any(folder.iterdir()):
            folder.rmdir()
    return {"removed_files": removed}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["write", "verify", "clean"])
    parser.add_argument("root", help="drive or folder to test")
    parser.add_argument("--limit-gb", type=float, help="write at most this much")
    parser.add_argument("--expect-bytes", type=int, help="override written_bytes saved by write")
    args = parser.parse_args(argv)
    if args.command == "write":
        limit = int(args.limit_gb * (1 << 30)) if args.limit_gb else None
        result = write(args.root, limit)
    elif args.command == "verify":
        result = verify(args.root, args.expect_bytes)
    else:
        result = clean(args.root)
    print(json.dumps(result))
    return 1 if result.get("passed") is False else 0


if __name__ == "__main__":
    raise SystemExit(main())

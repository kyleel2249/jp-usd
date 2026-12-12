"""Measure how much data a drive really keeps, using only its free space.

  write  E:\\   fill free space with patterned test files
  (eject and reconnect the drive so reads cannot come from the OS cache)
  verify E:\\   read the files back and count good and bad bytes
  clean  E:\\   delete the test files
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
from pathlib import Path

FOLDER = "jpusd-capacity-test"
BLOCK = 1 << 20
BLOCKS_PER_FILE = 256  # 256 MiB files stay under the FAT32 size limit


def pattern(file_no: int, block_no: int, size: int) -> bytes:
    """Unique per position, so wrapped-around writes on fake drives are caught."""
    return hashlib.shake_256(f"jpusd:{file_no}:{block_no}".encode()).digest(size)


def write(root, limit=None, block=BLOCK, per_file=BLOCKS_PER_FILE) -> dict:
    folder = Path(root) / FOLDER
    folder.mkdir(exist_ok=False)  # never mix with an earlier run
    total, file_no, stopped = 0, 0, None
    while stopped is None:
        try:
            with open(folder / f"{file_no:06d}.bin", "xb", buffering=0) as out:
                for block_no in range(per_file):
                    size = block if limit is None else min(block, limit - total)
                    if size <= 0:
                        stopped = "limit reached"
                        break
                    written = out.write(pattern(file_no, block_no, size))
                    total += written
                    if written < size:
                        stopped = "drive full"
                        break
                os.fsync(out.fileno())
        except OSError as exc:
            stopped = "drive full" if exc.errno == errno.ENOSPC else f"write error: {exc}"
        file_no += 1
    return {"written_bytes": total, "stopped": stopped}


def verify(root, expect=None, block=BLOCK) -> dict:
    folder = Path(root) / FOLDER
    if not folder.is_dir():
        raise FileNotFoundError(f"No test data in {root}. Run write first.")
    good = bad = 0
    for path in sorted(folder.glob("*.bin")):
        file_no, block_no = int(path.stem), 0
        try:
            with open(path, "rb", buffering=0) as stream:
                while data := stream.read(block):
                    if data == pattern(file_no, block_no, len(data)):
                        good += len(data)
                    else:
                        bad += len(data)
                    block_no += 1
        except OSError:
            remaining = max(path.stat().st_size - block_no * block, 0)
            bad += remaining
    missing = max(expect - good - bad, 0) if expect else 0
    return {"good_bytes": good, "bad_bytes": bad, "missing_bytes": missing,
            "passed": good > 0 and not bad and not missing}


def clean(root) -> dict:
    folder = Path(root) / FOLDER
    removed = 0
    if folder.is_dir():
        for path in folder.glob("[0-9]" * 6 + ".bin"):
            path.unlink()
            removed += 1
        if not any(folder.iterdir()):
            folder.rmdir()
    return {"removed_files": removed}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["write", "verify", "clean"])
    parser.add_argument("root", help="drive or folder to test")
    parser.add_argument("--limit-gb", type=float, help="write at most this much")
    parser.add_argument("--expect-bytes", type=int, help="written_bytes reported by write")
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

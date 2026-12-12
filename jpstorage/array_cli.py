"""Manage redundant arrays and virtual disks over regular member files (not physical disks)."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .array import LEVELS, ArrayError, RedundantArray
from .blockpool import ExtentBlockPool
from .virtualdisk import VirtualDiskManager

_COPY = 1 << 20


def _disk_id(manager: VirtualDiskManager, key: str) -> str:
    """Accept a virtual disk's id or its name."""
    for disk in manager.list():
        if key in (disk["id"], disk["name"]):
            return disk["id"]
    raise KeyError(f"no virtual disk called {key}")


def _status(array: RedundantArray) -> dict:
    manager = VirtualDiskManager(array)
    return {**array.capacity(), "pool": manager.pool_capacity(),
            "member_detail": array.members(), "virtual_disks": manager.list()}


def _import(manager, disk_id: str, source: Path) -> dict:
    info = manager.info(disk_id)
    size = source.stat().st_size
    if size > info["size_bytes"]:
        raise ArrayError("File is larger than the virtual disk.")
    sector, offset = info["sector_size"], 0
    with source.open("rb") as stream:
        for block in iter(lambda: stream.read(_COPY), b""):
            padded = block + bytes(-len(block) % sector)
            manager.write(disk_id, offset, padded)
            offset += len(padded)
    manager.flush(disk_id)
    return {"imported_bytes": size}


def _export(manager, disk_id: str, destination: Path, length: int | None) -> dict:
    info = manager.info(disk_id)
    length = info["size_bytes"] if length is None else length
    if not 0 <= length <= info["size_bytes"]:
        raise ArrayError("Length is outside the virtual disk.")
    sector = info["sector_size"]
    # "x": never overwrite; remove our own partial file if a read fails.
    with destination.open("xb") as stream:
        try:
            for offset in range(0, length, _COPY):
                want = min(_COPY, length - offset)
                stream.write(manager.read(disk_id, offset, want + (-want % sector))[:want])
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            destination.unlink(missing_ok=True)
            raise
    return {"exported_bytes": length}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jp-usd-array", description=__doc__)
    parser.add_argument("--root", required=True, help="array metadata directory")
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create", help="create an array over blank member files")
    create.add_argument("level", choices=sorted(LEVELS))
    create.add_argument("members", nargs="+")
    create.add_argument("--image-bytes", type=int, help="create the member files with this size")
    create.add_argument("--chunk", type=int, default=65536)
    create.add_argument("--sector-size", type=int, choices=(512, 4096), default=512)

    commands.add_parser("status", help="health, members and virtual disks")
    commands.add_parser("scrub", help="verify and repair").add_argument("--no-repair", action="store_true")
    commands.add_parser("add", help="grow a span array").add_argument("path")
    replace = commands.add_parser("replace", help="swap a lost member for a blank file")
    replace.add_argument("slot", type=int)
    replace.add_argument("path")
    rebuild = commands.add_parser("rebuild", help="restore redundancy; safe to interrupt and re-run")
    rebuild.add_argument("slot", type=int)
    rebuild.add_argument("--max-rows", type=int)

    disk = commands.add_parser("disk", help="virtual disks").add_subparsers(dest="action", required=True)
    disk.add_parser("list")
    new = disk.add_parser("create")
    new.add_argument("name")
    new.add_argument("bytes", type=int)
    resize = disk.add_parser("resize")
    resize.add_argument("disk")
    resize.add_argument("bytes", type=int)
    resize.add_argument("--allow-shrink", action="store_true")
    delete = disk.add_parser("delete")
    delete.add_argument("disk")
    delete.add_argument("--confirm-name", required=True)
    for name in ("attach", "detach"):
        disk.add_parser(name).add_argument("disk")
    load = disk.add_parser("import", help="copy a file onto an attached disk")
    load.add_argument("disk")
    load.add_argument("file")
    save = disk.add_parser("export", help="copy an attached disk into a new file")
    save.add_argument("disk")
    save.add_argument("file")
    save.add_argument("--bytes", type=int)
    return parser


def _run(args) -> dict:
    if args.command == "create":
        if args.image_bytes is not None:
            for member in args.members:
                ExtentBlockPool.create_member_image(member, args.image_bytes)
        array = RedundantArray.create(args.root, args.level, args.members,
                                      chunk_size=args.chunk, sector_size=args.sector_size)
        return _status(array)
    array = RedundantArray(args.root)
    if args.command == "status":
        return _status(array)
    if args.command == "scrub":
        return array.scrub(repair=not args.no_repair)
    if args.command == "add":
        array.add_member(args.path)
        return array.capacity()
    if args.command == "replace":
        array.replace_member(args.slot, args.path)
        return array.capacity()
    if args.command == "rebuild":
        return array.rebuild(args.slot, max_rows=args.max_rows)
    manager = VirtualDiskManager(array)
    if args.action == "list":
        return {"virtual_disks": manager.list()}
    if args.action == "create":
        return manager.create(args.name, args.bytes)
    disk_id = _disk_id(manager, args.disk)
    if args.action == "resize":
        return manager.resize(disk_id, args.bytes, allow_shrink=args.allow_shrink)
    if args.action == "delete":
        manager.delete(disk_id, confirm_name=args.confirm_name)
        return {"deleted": args.disk}
    if args.action in ("attach", "detach"):
        manager.set_attached(disk_id, args.action == "attach")
        return manager.info(disk_id)
    if args.action == "import":
        return _import(manager, disk_id, Path(args.file))
    return _export(manager, disk_id, Path(args.file), args.bytes)


def main(argv=None) -> int:
    """Exit status: 0 done, 1 error, 2 done but the array needs attention."""
    args = _parser().parse_args(argv)
    try:
        result = _run(args)
    except (ArrayError, OSError, ValueError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(result))
    unhealthy = result.get("health", "healthy") != "healthy" or bool(result.get("unrecoverable"))
    return 2 if unhealthy else 0


if __name__ == "__main__":
    sys.exit(main())

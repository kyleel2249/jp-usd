"""Manage a file-backed block pool. Members are regular files, never physical disks."""
from __future__ import annotations

import argparse
import json
import sys

from .block_backend import BlockDeviceError
from .blockpool import BlockPoolError, ExtentBlockPool


def main(argv=None):
    parser = argparse.ArgumentParser(prog="jp-usd-blockpool", description=__doc__)
    parser.add_argument("--pool", required=True, help="pool metadata directory")
    parser.add_argument("--extent-bytes", type=int, default=4 * 1024 * 1024)
    commands = parser.add_subparsers(dest="command", required=True)
    image = commands.add_parser("create-image", help="create a new empty member file")
    image.add_argument("path")
    image.add_argument("bytes", type=int)
    add = commands.add_parser("add", help="register a member file")
    add.add_argument("member_id")
    add.add_argument("path")
    add.add_argument("--sector-size", type=int, choices=(512, 4096), default=512)
    commands.add_parser("allocate", help="grow the virtual disk").add_argument("--bytes", type=int)
    commands.add_parser("status")
    commands.add_parser("check")
    commands.add_parser("flush")
    for name in ("evacuate", "remove"):
        commands.add_parser(name).add_argument("member_id")
    shrink = commands.add_parser("shrink", help="cut the end off the virtual disk")
    shrink.add_argument("bytes", type=int)
    shrink.add_argument("--discard-data", action="store_true")
    args = parser.parse_args(argv)

    try:
        if args.command == "create-image":
            result = {"created": str(ExtentBlockPool.create_member_image(args.path, args.bytes))}
        else:
            pool = ExtentBlockPool(args.pool, extent_bytes=args.extent_bytes)
            if args.command == "add":
                result = pool.add_member(args.member_id, args.path, sector_size=args.sector_size)
            elif args.command == "allocate":
                result = pool.allocate(max_bytes=args.bytes)
            elif args.command == "status":
                result = {"capacity": pool.capacity(), "members": pool.members()}
            elif args.command == "check":
                result = pool.check()
            elif args.command == "flush":
                pool.flush()
                result = {"flushed": True}
            elif args.command == "evacuate":
                result = pool.evacuate_member(args.member_id)
            elif args.command == "remove":
                pool.remove_member(args.member_id)
                result = {"removed": args.member_id}
            else:
                result = pool.shrink(args.bytes, discard_data=args.discard_data)
    except (BlockPoolError, BlockDeviceError, OSError, ValueError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0 if result.get("healthy", True) else 2


if __name__ == "__main__":
    sys.exit(main())

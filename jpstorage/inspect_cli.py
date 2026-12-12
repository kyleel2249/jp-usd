"""Command-line front end for the read-only drive inspector."""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import drive_identity, drive_inspector as di


def _int(text: str) -> int:
    try:
        return int(text, 0)  # accepts 4096, 0x1000, 0o10, 0b101
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from exc


def render_analysis(report: dict) -> str:
    lines = [f"{report['target']} - {report['size_human']} ({report['size_bytes']} bytes), "
             f"{report['sector_count']} sectors of {report['sector_size']} bytes",
             f"Partition scheme: {report['scheme'].upper()}"]
    if report["mbr"]:
        mbr = report["mbr"]
        lines.append(f"MBR disk signature {mbr['disk_signature']}, boot code "
                     f"{'present' if mbr['boot_code_present'] else 'absent'}"
                     f"{' (GPT protective)' if mbr['protective'] else ''}")
    if report["gpt"]:
        gpt = report["gpt"]
        lines.append(f"GPT {gpt['revision']} disk GUID {gpt['disk_guid']} - header CRC "
                     f"{'OK' if gpt.get('header_crc32_ok') else 'BAD'}, entries CRC "
                     f"{'OK' if gpt.get('entries_crc32_ok') else 'BAD'}, backup header "
                     f"{'present' if gpt.get('backup_header_present') else 'MISSING'}")
        lines += [f"  ! {problem}" for problem in gpt["problems"]]
    for part in report["partitions"]:
        name = f' "{part["name"]}"' if part.get("name") else ""
        lines.append(f"\nPartition {part['index']}: {part['type']}{name}\n"
                     f"  start LBA {part['start_lba']} (byte {part['start_offset']}), {part['size_human']}")
        lines += [f"  Filesystem: {fs['type']} {json.dumps(fs['details'])}" for fs in part["filesystems"]]
    lines += [f"\nWhole-device filesystem: {fs['type']} {json.dumps(fs['details'])}"
              for fs in report["whole_device_filesystems"]]
    lines.append(f"\nFirst MiB entropy {report['first_mib_entropy']} ({report['first_mib_class']}); "
                 f"first sector SHA-256 {report['first_sector_sha256']}")
    lines.append("\nFirst sector:\n" + "\n".join(report["first_sector_hex"]))
    return "\n".join(lines)


def render_dump(report: dict, view: str) -> str:
    head = (f"{report['target']} offset {report['offset']} length {report['length']} of "
            f"{report['size_bytes']} - entropy {report['entropy']} ({report['entropy_class']})\n"
            f"SHA-256 {report['sha256']}\n")
    if view == "bits":
        return head + "\n".join(report["bits"])
    if view == "ascii":
        return head + report["ascii"]
    if view == "strings":
        return head + "\n".join(f"{s['offset']} [{s['encoding']}] {s['text']}" for s in report["strings"])
    return head + "\n".join(report["hex"])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="jp-usd-inspect",
        description="Read-only drive/image inspector: hex, bits, ASCII, partitions, filesystems, identity.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("devices", help="list drives reported by the operating system")
    dump = sub.add_parser("dump", help="show raw bytes as hex, bits, ASCII or strings")
    dump.add_argument("path")
    dump.add_argument("--offset", type=_int, default=0)
    dump.add_argument("--length", type=_int, default=512)
    dump.add_argument("--view", choices=("hex", "bits", "ascii", "strings"), default="hex")
    dump.add_argument("--width", type=_int, choices=(8, 16, 32), default=16)
    for name, text in (("analyze", "decode partition map and filesystems"),
                       ("identity", "read drive-reported identity, capacity, capabilities and health")):
        item = sub.add_parser(name, help=text)
        item.add_argument("path")
    for item in sub.choices.values():
        item.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)
    try:
        if args.command == "devices":
            result = {"devices": drive_identity.list_devices()}
            text = "\n".join(f"{d.get('path') or d.get('name')}  {d.get('model') or 'unknown'}  "
                             f"{d.get('capacity_human') or '?'}  {d.get('media') or ''}"
                             for d in result["devices"]) or "No drives reported."
        elif args.command == "identity":
            result = drive_identity.identity(args.path)
            text = json.dumps({"sources": result["sources"], "errors": result["errors"]}, indent=2)
        else:
            with di.RawSource(args.path) as source:
                if args.command == "dump":
                    result = di.dump(source, args.offset, args.length, args.width)
                    text = render_dump(result, args.view)
                else:
                    result = di.analyze(source)
                    text = render_analysis(result)
    except di.InspectError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        print(json.dumps(result, indent=2) if args.json else text)
        sys.stdout.flush()
    except BrokenPipeError:  # e.g. piped into `head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    sys.exit(main())

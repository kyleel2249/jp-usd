"""Diagnose missing partitions and repair partition tables and boot sectors.

``diagnose`` and ``plan`` never write. ``apply`` writes only the sectors listed in
a plan, after the caller repeats the plan ID and after the original bytes have
been saved to an undo file. It never formats or writes inside file data.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import uuid
import zlib

from . import drive_inspector as di

MIB = 1024 * 1024
ENTRY_COUNT, ENTRY_SIZE = 128, 128
BASIC_DATA = "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7"
LINUX_FS = "0FC63DAF-8483-4772-8E79-3D69D8477DE4"
SUPPORTED = {"NTFS": (0x07, BASIC_DATA), "exFAT": (0x07, BASIC_DATA), "FAT32": (0x0C, BASIC_DATA),
             "FAT16": (0x0E, BASIC_DATA), "ext2": (0x83, LINUX_FS), "ext3": (0x83, LINUX_FS),
             "ext4": (0x83, LINUX_FS)}
EXTENDED = (0x05, 0x0F, 0x85)


def sector_size(source: di.RawSource, override: int | None = None) -> int:
    if override:
        if override not in (512, 4096):
            raise di.InspectError("Sector size must be 512 or 4096.")
        return override
    if os.name == "nt" and source._is_device:  # pragma: no cover - needs Windows
        import ctypes
        import msvcrt
        from ctypes import wintypes
        out, got = ctypes.create_string_buffer(24), wintypes.DWORD(0)
        if ctypes.windll.kernel32.DeviceIoControl(
                wintypes.HANDLE(msvcrt.get_osfhandle(source._file.fileno())), 0x00070000,
                None, 0, out, 24, ctypes.byref(got), None):
            return struct.unpack_from("<I", out.raw, 20)[0]
    return di.detect_sector_size(source)


# ------------------------------------------------------------------- GPT

def read_gpt_copy(source, lba: int, size: int) -> dict | None:
    """Return a GPT copy only when its header and entry CRCs and position all check out."""
    head = source.read_at(lba * size, size)
    if len(head) < 92 or head[:8] != b"EFI PART":
        return None
    length, crc = struct.unpack("<II", head[12:20])
    if not 92 <= length <= size:
        return None
    if zlib.crc32(head[:16] + bytes(4) + head[20:length]) != crc:
        return None
    current, _, first, last = struct.unpack("<QQQQ", head[24:56])
    entries_lba, count, entry_size, entries_crc = struct.unpack("<QIII", head[72:92])
    if current != lba or entry_size < 128 or entry_size % 8 or count * entry_size > di.GPT_MAX_ENTRY_BYTES:
        return None
    entries = source.read_at(entries_lba * size, count * entry_size)
    if len(entries) != count * entry_size or zlib.crc32(entries) != entries_crc:
        return None
    return {"header": head, "entries": entries, "count": count, "entry_size": entry_size,
            "first": first, "last": last}


def gpt_partitions(copy: dict, size: int) -> list[dict]:
    result = []
    for index in range(copy["count"]):
        raw = copy["entries"][index * copy["entry_size"]:(index + 1) * copy["entry_size"]]
        if any(raw[:16]):
            first, last = struct.unpack("<QQ", raw[32:48])
            result.append({"start": first * size, "size": (last - first + 1) * size})
    return result


def _sectors(data: bytes, size: int) -> bytes:
    return data + bytes(-len(data) % size)


def _header(template: bytes, current: int, other: int, entries_lba: int, size: int) -> bytes:
    length = struct.unpack_from("<I", template, 12)[0]
    head = bytearray(template[:length])
    struct.pack_into("<QQ", head, 24, current, other)
    struct.pack_into("<Q", head, 72, entries_lba)
    head[16:20] = bytes(4)
    struct.pack_into("<I", head, 16, zlib.crc32(bytes(head)))
    return _sectors(bytes(head), size)


def _mbr(sector: bytes, entries: list[tuple], size: int) -> bytes:
    """Replace only the four MBR slots and signature; boot code is preserved."""
    out = bytearray(_sectors(sector, size))
    out[446:510] = bytes(64)
    for slot, (kind, start, count) in enumerate(entries):
        out[446 + slot * 16:462 + slot * 16] = struct.pack(
            "<B3sB3sII", 0, b"\xfe\xff\xff", kind, b"\xfe\xff\xff", start, count)
    out[510:512] = b"\x55\xaa"
    return bytes(out)


def _protective(source, size: int) -> list[tuple]:
    last = source.size // size - 1
    sector = source.read_at(0, size)
    return [(0, _mbr(sector, [(0xEE, 1, min(last, 0xFFFFFFFF))], size))]


def build_gpt(source, partitions: list[dict], size: int) -> list[tuple]:
    total = source.size // size
    array_sectors = -(-ENTRY_COUNT * ENTRY_SIZE // size)
    first, last = 2 + array_sectors, total - 2 - array_sectors
    entries = bytearray(ENTRY_COUNT * ENTRY_SIZE)
    for index, part in enumerate(partitions):
        start, end = part["start"] // size, (part["start"] + part["size"]) // size - 1
        if start < first or end > last:
            raise di.InspectError("A found volume overlaps where GPT must be stored; use --scheme mbr.")
        entries[index * ENTRY_SIZE:(index + 1) * ENTRY_SIZE] = struct.pack(
            "<16s16sQQQ72s", uuid.UUID(SUPPORTED[part["type"]][1]).bytes_le, uuid.uuid4().bytes_le,
            start, end, 0, "Recovered".encode("utf-16le"))
    template = struct.pack("<8sIIIIQQQQ16sQIII", b"EFI PART", 0x10000, 92, 0, 0, 1, total - 1, first, last,
                           uuid.uuid4().bytes_le, 2, ENTRY_COUNT, ENTRY_SIZE, zlib.crc32(bytes(entries)))
    body = _sectors(bytes(entries), size)
    backup_entries = total - 1 - array_sectors
    return [(backup_entries * size, body), ((total - 1) * size, _header(template, total - 1, 1, backup_entries, size)),
            (2 * size, body), (size, _header(template, 1, total - 1, 2, size))] + _protective(source, size)


def restore_gpt(source, good: dict, from_primary: bool, size: int) -> list[tuple]:
    total = source.size // size
    body = _sectors(good["entries"], size)
    array_sectors = len(body) // size
    if from_primary:
        current, other, entries_lba = total - 1, 1, total - 1 - array_sectors
    else:
        current, other, entries_lba = 1, total - 1, 2
    if good["last"] >= total - 1 - array_sectors:
        raise di.InspectError("GPT describes a larger disk than this one; check the USB enclosure or adapter.")
    return [(entries_lba * size, body),
            (current * size, _header(good["header"], current, other, entries_lba, size))]


# ------------------------------------------------------- volumes and boot sectors

def volume_at(source, offset: int, size: int) -> dict | None:
    for found in di.detect_filesystem(source, offset):
        if found["type"] in SUPPORTED:
            length = found["details"]["capacity_bytes"]
            if found["type"] == "NTFS":
                length += size  # the backup boot sector follows the volume
            if 0 < length <= source.size - offset:
                return {"type": found["type"], "start": offset, "size": length}
    return None


def scan(source, size: int, max_bytes: int | None = None, progress=None) -> list[dict]:
    """Look for filesystems at 1 MiB boundaries (and legacy sector 63)."""
    end = min(source.size, max_bytes or source.size)
    found, offset, legacy = [], 0, 63 * size
    while offset < end:
        step = legacy if offset == 0 else (MIB if offset == legacy else offset + MIB)
        volume = volume_at(source, offset, size) if offset else None
        if volume:
            found.append(volume)
            step = -(-(offset + volume["size"]) // MIB) * MIB
        if progress and offset % (1024 * MIB) == 0:
            progress(offset, end)
        offset = step
    return found


def _exfat_region_ok(region: bytes, size: int) -> bool:
    checksum = 0
    for i, byte in enumerate(region[:11 * size]):
        if i not in (106, 107, 112):
            checksum = (((checksum & 1) << 31) + (checksum >> 1) + byte) & 0xFFFFFFFF
    return region[11 * size:12 * size] == struct.pack("<I", checksum) * (size // 4)


def boot_repair(source, part: dict, size: int) -> dict | None:
    """Find an intact backup boot record for a listed partition whose first sector is damaged."""
    start, length = part["start"], part["size"]
    if start + length > source.size or di.detect_filesystem(source, start):
        return None
    backup = source.read_at(start + length - size, size)
    if backup[3:11] == b"NTFS    " and backup[510:512] == b"\x55\xaa":
        return {"type": "NTFS", "start": start, "write": backup}
    region = source.read_at(start + 12 * size, 12 * size)
    if region[3:11] == b"EXFAT   " and _exfat_region_ok(region, size):
        return {"type": "exFAT", "start": start, "write": region}
    fat = source.read_at(start + 6 * size, size)
    if fat[82:87] == b"FAT32" and di._fat(fat):
        return {"type": "FAT32", "start": start, "write": fat}
    return None


# ------------------------------------------------------------- diagnosis

def diagnose(source, override=None, max_bytes=None, progress=None) -> dict:
    size = sector_size(source, override)
    total = source.size // size
    report = {"target": source.path, "size_bytes": source.size, "sector_size": size,
              "findings": [], "action": None, "partitions": []}
    note = report["findings"].append
    first = source.read_at(0, size)
    mbr = di.decode_mbr(first, size)
    real = [p for p in (mbr or {}).get("partitions", []) if p["type_code"] != "0xEE"]
    if not (mbr and mbr["valid_partition_table"]):
        real = []
    primary = read_gpt_copy(source, 1, size) if total > 2 else None
    backup = read_gpt_copy(source, total - 1, size) if total > 2 else None
    other = 4096 if size == 512 else 512
    if not (primary or backup) and source.size > 2 * other and read_gpt_copy(source, 1, other):
        note(f"A valid GPT exists for {other}-byte sectors but the drive now reports {size}. "
             "The enclosure or adapter changed the sector size: reconnect it the original way. Nothing to write.")
        return report
    stale = bool(real) and not (mbr and mbr["protective"])
    if (primary or backup) and not stale:
        parts = gpt_partitions(primary or backup, size)
        if primary and backup:
            note("Both GPT copies are valid.")
        else:
            note(f"The {'backup' if primary else 'primary'} GPT is damaged; the other copy is intact.")
            report.update(action="restore-gpt", from_primary=bool(primary))
    elif real:
        parts = [{"start": p["start_offset"], "size": p["size_bytes"]} for p in real
                 if int(p["type_code"], 16) not in EXTENDED]
        note("MBR partition table is readable.")
        if len(parts) != len(real):
            note("Extended partitions are present; their logical drives are not analyzed or modified.")
    else:
        parts = []
        if di.detect_filesystem(source, 0):
            note("The filesystem covers the whole drive (no partition table). Do not initialize it.")
            return report
        note("No usable partition table. Windows shows this as RAW or 'Not Initialized'.")
        volumes = scan(source, size, max_bytes, progress)
        report["partitions"] = volumes
        if volumes:
            report["action"] = "rebuild-table"
            report["gpt_traces"] = any(source.read_at(lba * size, 8) == b"EFI PART" for lba in (1, total - 1))
        else:
            note("No supported filesystem found: blank, encrypted, overwritten or failing media.")
        return report
    for part in parts:
        fix = boot_repair(source, part, size)
        kinds = [f["type"] for f in di.detect_filesystem(source, part["start"])]
        report["partitions"].append({**part, "type": kinds[0] if kinds else None,
                                     "boot_repairable": bool(fix)})
        if fix:
            note(f"Partition at byte {part['start']}: {fix['type']} boot sector damaged, backup intact.")
            report["action"] = report["action"] or "restore-boot"
        elif not kinds:
            note(f"Partition at byte {part['start']}: no recognised filesystem and no usable backup.")
    return report


def plan(source, override=None, scheme=None, max_bytes=None, progress=None) -> dict:
    """Turn a diagnosis into the exact sectors that would be written."""
    report = diagnose(source, override, max_bytes, progress)
    size, action, writes = report["sector_size"], report["action"], []
    if action == "restore-gpt":
        total = source.size // size
        good = read_gpt_copy(source, 1 if report["from_primary"] else total - 1, size)
        writes = restore_gpt(source, good, report["from_primary"], size)
        mbr = di.decode_mbr(source.read_at(0, size), size)
        if not (mbr and mbr["protective"]):
            writes += _protective(source, size)
    elif action == "restore-boot":
        for part in report["partitions"]:
            fix = boot_repair(source, part, size)
            if fix:
                writes.append((fix["start"], fix["write"]))
    elif action == "rebuild-table":
        volumes = report["partitions"]
        fits = len(volumes) <= 4 and all((v["start"] + v["size"]) // size <= 0xFFFFFFFF for v in volumes)
        scheme = scheme or ("gpt" if report["gpt_traces"] or not fits else "mbr")
        if scheme == "mbr":
            if not fits:
                raise di.InspectError("These volumes do not fit in an MBR; use --scheme gpt.")
            writes = [(0, _mbr(source.read_at(0, size), [
                (SUPPORTED[v["type"]][0], v["start"] // size, v["size"] // size) for v in volumes], size))]
            if not any(writes[0][1][440:444]):  # Windows wants a non-zero MBR disk signature
                sector = writes[0][1]
                writes = [(0, sector[:440] + os.urandom(3) + b"\x01" + sector[444:])]
        else:
            writes = build_gpt(source, volumes, size)
        report["scheme"] = scheme
    digest = hashlib.sha256()
    for offset, data in writes:
        # Hashes the current bytes, not new random GUIDs: the ID changes if the disk changes.
        digest.update(struct.pack("<QQ", offset, len(data)) + source.read_at(offset, len(data)))
    report["writes"] = writes
    report["plan_id"] = digest.hexdigest()[:12] if writes else None
    return report


# ----------------------------------------------------------------- writing

def _write(path: str, writes: list[tuple]) -> None:
    flags = os.O_RDWR | getattr(os, "O_BINARY", 0)
    if os.name != "nt" and not os.path.isfile(path):
        flags |= os.O_EXCL  # Linux refuses this while any partition is mounted
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise di.InspectError(f"Cannot open for writing (unmount it, run as administrator): {exc.strerror}") from exc
    try:
        for offset, data in writes:
            os.lseek(fd, offset, os.SEEK_SET)
            if os.write(fd, data) != len(data):
                raise di.InspectError(f"Short write at byte {offset}; run undo.")
        os.fsync(fd)
    except OSError as exc:
        raise di.InspectError(f"Write failed: {exc.strerror}; run undo.") from exc
    finally:
        os.close(fd)
    with di.RawSource(path) as source:
        if any(source.read_at(offset, len(data)) != data for offset, data in writes):
            raise di.InspectError("Read-back does not match; the drive did not keep the data. Run undo.")


def apply(path: str, confirm: str, undo_path: str, override=None, scheme=None, max_bytes=None) -> dict:
    with di.RawSource(path) as source:
        report = plan(source, override, scheme, max_bytes)
        if not report["writes"]:
            raise di.InspectError("Nothing to repair.")
        if confirm != report["plan_id"]:
            raise di.InspectError("Plan ID does not match. Run 'plan' again and review it.")
        saved = [{"offset": o, "data": source.read_at(o, len(d)).hex()} for o, d in report["writes"]]
        target = source.path
    with open(undo_path, "x", encoding="utf-8") as out:  # never overwrite an earlier undo file
        json.dump({"target": target, "sectors": saved}, out)
        out.flush()
        os.fsync(out.fileno())
    _write(target, report["writes"])
    return {"applied": report["action"], "target": target, "undo_file": undo_path}


def undo(path: str, undo_path: str) -> dict:
    target = di.validate_target(path)
    with open(undo_path, encoding="utf-8") as handle:
        saved = json.load(handle)
    if saved.get("target") != target:
        raise di.InspectError("This undo file belongs to a different target.")
    _write(target, [(s["offset"], bytes.fromhex(s["data"])) for s in saved["sectors"]])
    return {"undone": target}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="jp-usd-recover", description=__doc__)
    parser.add_argument("command", choices=("diagnose", "plan", "apply", "undo"))
    parser.add_argument("path")
    parser.add_argument("--sector-size", type=int, choices=(512, 4096))
    parser.add_argument("--scheme", choices=("mbr", "gpt"))
    parser.add_argument("--scan-limit-gib", type=int)
    parser.add_argument("--confirm", help="plan ID printed by 'plan'")
    parser.add_argument("--undo-file", help="keep this on a DIFFERENT drive")
    args = parser.parse_args(argv)
    limit = args.scan_limit_gib * 1024 * MIB if args.scan_limit_gib else None
    progress = lambda done, end: print(f"scanned {done // (1024 * MIB)} of {end // (1024 * MIB)} GiB",  # noqa: E731
                                       file=sys.stderr)
    try:
        if args.command in ("apply", "undo"):
            if not args.undo_file or (args.command == "apply" and not args.confirm):
                parser.error("apply needs --confirm and --undo-file; undo needs --undo-file")
            result = apply(args.path, args.confirm, args.undo_file, args.sector_size, args.scheme, limit) \
                if args.command == "apply" else undo(args.path, args.undo_file)
        else:
            with di.RawSource(args.path) as source:
                if args.command == "plan":
                    result = plan(source, args.sector_size, args.scheme, limit, progress)
                    result["writes"] = [{"offset": o, "bytes": len(d)} for o, d in result["writes"]]
                else:
                    result = diagnose(source, args.sector_size, limit, progress)
        print(json.dumps(result, indent=2))
        return 0
    except (di.InspectError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

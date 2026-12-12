"""Read-only physical-drive and disk-image inspector.

Turns raw drive bytes into hexadecimal, binary (bits), ASCII/UTF-16 text and
decoded on-disk structures: MBR, GPT (with CRC validation), and filesystem or
container signatures (NTFS, FAT12/16/32, exFAT, ext2/3/4, XFS, Btrfs, ISO 9660,
HFS+, APFS, LUKS, BitLocker, ReFS, swap, LVM2, Linux md).

Safety: this module only ever opens targets with mode ``rb`` and exposes no
write, erase, trim, format or firmware path. Targets are limited to absolute
image files and block devices (or Windows ``\\\\.\\PhysicalDriveN`` / ``\\\\.\\X:``).
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import stat
import struct
import uuid
import zlib
from pathlib import Path

MAX_DUMP_BYTES = 64 * 1024
MAX_SCAN_BYTES = 1024 * 1024
DEVICE_ALIGN = 4096
GPT_MAX_ENTRY_BYTES = 1024 * 1024
_WIN_DEVICE = re.compile(r"^\\\\\.\\(PHYSICALDRIVE\d{1,3}|[A-Z]:)$", re.I)


class InspectError(ValueError):
    """Raised for invalid targets, ranges or unreadable media."""


def validate_target(path) -> str:
    """Accept only an absolute image file or a block device; never a directory."""
    if not isinstance(path, str) or not path.strip() or "\x00" in path:
        raise InspectError("A drive path or image file path is required.")
    path = path.strip()
    if os.name == "nt" and _WIN_DEVICE.match(path):
        return path
    candidate = Path(path)
    if not candidate.is_absolute():
        raise InspectError("A full (absolute) path is required.")
    try:
        mode = os.stat(candidate).st_mode
    except OSError as exc:
        raise InspectError(f"Cannot access target: {exc.strerror or exc}") from exc
    if stat.S_ISBLK(mode) or stat.S_ISREG(mode):
        return str(candidate)
    raise InspectError("Target must be a disk image file or a block device.")


def human_size(count: int) -> str:
    value, unit = float(count), "B"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if value < 1024 or unit == "PiB":
            break
        value /= 1024
    return f"{value:.2f} {unit}" if unit != "B" else f"{int(value)} B"


class RawSource:
    """Strictly read-only random-access reader with device sector alignment."""

    def __init__(self, path: str):
        self.path = validate_target(path)
        self._is_device = not Path(self.path).is_file() if os.name != "nt" else \
            bool(_WIN_DEVICE.match(self.path))
        try:
            self._file = open(self.path, "rb", buffering=0)
        except OSError as exc:
            raise InspectError(f"Cannot open target read-only: {exc.strerror or exc}. "
                               "Raw devices need administrator/root rights.") from exc
        self.size = self._measure()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self._file.close()

    def _measure(self) -> int:
        if not self._is_device:
            return os.fstat(self._file.fileno()).st_size
        try:
            return self._file.seek(0, os.SEEK_END)
        except OSError:
            if os.name == "nt":
                return self._windows_length()
            raise InspectError("Could not determine the device length.")

    def _windows_length(self) -> int:  # pragma: no cover - needs a Windows device
        import ctypes
        import msvcrt
        from ctypes import wintypes
        handle = msvcrt.get_osfhandle(self._file.fileno())
        length = ctypes.c_longlong(0)
        returned = wintypes.DWORD(0)
        ok = ctypes.windll.kernel32.DeviceIoControl(
            wintypes.HANDLE(handle), 0x0007405C, None, 0, ctypes.byref(length),
            ctypes.sizeof(length), ctypes.byref(returned), None)
        if not ok or length.value <= 0:
            raise InspectError("Windows did not report the device length.")
        return length.value

    def read_at(self, offset: int, length: int) -> bytes:
        """Read ``length`` bytes at ``offset``; short only at end of media."""
        if offset < 0 or length < 0:
            raise InspectError("Offset and length must not be negative.")
        if offset >= self.size or length == 0:
            return b""
        length = min(length, self.size - offset)
        align = DEVICE_ALIGN if self._is_device else 1
        start = offset - offset % align
        end = -(-(offset + length) // align) * align
        try:
            self._file.seek(start)
            raw = self._file.read(end - start)
        except OSError as exc:
            raise InspectError(f"Read failed at offset {offset}: {exc.strerror or exc}") from exc
        return raw[offset - start: offset - start + length]


# ---------------------------------------------------------------- byte views

def format_hex(data: bytes, base: int = 0, width: int = 16) -> list[str]:
    lines = []
    for i in range(0, len(data), width):
        chunk = data[i:i + width]
        cells = [f"{b:02x}" for b in chunk]
        left, right = " ".join(cells[:8]), " ".join(cells[8:])
        hexpart = (left + "  " + right).ljust(width * 3 + 1)
        text = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"{base + i:016x}  {hexpart} |{text}|")
    return lines


def format_bits(data: bytes, base: int = 0, width: int = 8) -> list[str]:
    return [f"{base + i:016x}  " + " ".join(f"{b:08b}" for b in data[i:i + width])
            for i in range(0, len(data), width)]


def ascii_text(data: bytes) -> str:
    return "".join(chr(b) if 32 <= b < 127 or b in (9, 10, 13) else "." for b in data)


def shannon_entropy(data: bytes) -> float:
    if not data:
        return 0.0
    total = len(data)
    counts = [0] * 256
    for byte in data:
        counts[byte] += 1
    return round(-sum(c / total * math.log2(c / total) for c in counts if c), 4)


def classify_entropy(value: float) -> str:
    if value < 0.5:
        return "empty/uniform"
    if value < 4.5:
        return "structured or text-like"
    if value < 7.5:
        return "mixed/compressed-like"
    return "random/encrypted/compressed-like"


def extract_strings(data: bytes, base: int = 0, min_len: int = 4, limit: int = 200) -> list[dict]:
    found = []
    for match in re.finditer(rb"[\x20-\x7e]{%d,}" % min_len, data):
        found.append({"offset": base + match.start(), "encoding": "ascii",
                      "text": match.group().decode("ascii")})
    for match in re.finditer(rb"(?:[\x20-\x7e]\x00){%d,}" % min_len, data):
        found.append({"offset": base + match.start(), "encoding": "utf-16le",
                      "text": match.group().decode("utf-16le")})
    found.sort(key=lambda item: item["offset"])
    return found[:limit]


def integer_views(data: bytes) -> dict:
    """Show the leading bytes as integers in both byte orders."""
    out = {}
    for size, code in ((1, "B"), (2, "H"), (4, "I"), (8, "Q")):
        if len(data) >= size:
            chunk = data[:size]
            out[f"u{size * 8}"] = {
                "little_endian": struct.unpack("<" + code, chunk)[0],
                "big_endian": struct.unpack(">" + code, chunk)[0]}
    return out


def dump(source: RawSource, offset: int, length: int, width: int = 16) -> dict:
    if not isinstance(offset, int) or not isinstance(length, int) or isinstance(offset, bool):
        raise InspectError("Offset and length must be integers.")
    if width not in (8, 16, 32):
        raise InspectError("Width must be 8, 16 or 32 bytes per row.")
    if not 1 <= length <= MAX_DUMP_BYTES:
        raise InspectError(f"Length must be between 1 and {MAX_DUMP_BYTES} bytes.")
    if offset < 0 or offset >= source.size:
        raise InspectError("Offset is outside the target.")
    data = source.read_at(offset, length)
    return {
        "target": source.path, "offset": offset, "length": len(data), "size_bytes": source.size,
        "next_offset": offset + len(data) if offset + len(data) < source.size else None,
        "hex": format_hex(data, offset, width), "bits": format_bits(data, offset, 8),
        "ascii": ascii_text(data), "strings": extract_strings(data, offset),
        "integers": integer_views(data), "entropy": shannon_entropy(data),
        "entropy_class": classify_entropy(shannon_entropy(data)),
        "sha256": hashlib.sha256(data).hexdigest(), "read_only": True}


# ----------------------------------------------------------- partition maps

MBR_TYPES = {
    0x00: "Empty", 0x01: "FAT12", 0x04: "FAT16 (<32 MiB)", 0x05: "Extended (CHS)",
    0x06: "FAT16B", 0x07: "NTFS / exFAT / HPFS", 0x0B: "FAT32 (CHS)", 0x0C: "FAT32 (LBA)",
    0x0E: "FAT16 (LBA)", 0x0F: "Extended (LBA)", 0x27: "Windows recovery (hidden NTFS)",
    0x42: "Windows dynamic disk (LDM)", 0x82: "Linux swap", 0x83: "Linux filesystem",
    0x85: "Linux extended", 0x8E: "Linux LVM", 0xA5: "FreeBSD", 0xA6: "OpenBSD",
    0xA8: "Apple UFS", 0xAF: "Apple HFS/HFS+", 0xEE: "GPT protective", 0xEF: "EFI System",
    0xFB: "VMware VMFS", 0xFC: "VMware swap", 0xFD: "Linux RAID autodetect"}

GPT_TYPES = {
    "00000000-0000-0000-0000-000000000000": "Unused",
    "C12A7328-F81F-11D2-BA4B-00A0C93EC93B": "EFI System Partition",
    "21686148-6449-6E6F-744E-656564454649": "BIOS boot",
    "E3C9E316-0B5C-4DB8-817D-F92DF00215AE": "Microsoft reserved",
    "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7": "Microsoft basic data",
    "5808C8AA-7E8F-42E0-85D2-E1E90434CFB3": "Windows LDM metadata",
    "AF9B60A0-1431-4F62-BC68-3311714A69AD": "Windows LDM data",
    "DE94BBA4-06D1-4D40-A16A-BFD50179D6AC": "Windows recovery",
    "0FC63DAF-8483-4772-8E79-3D69D8477DE4": "Linux filesystem",
    "0657FD6D-A4AB-43C4-84E5-0933C84B4F4F": "Linux swap",
    "E6D6D379-F507-44C2-A23C-238F2A3DF928": "Linux LVM",
    "A19D880F-05FC-4D3B-A006-743F0F84911E": "Linux RAID",
    "933AC7E1-2EB4-4F13-B844-0E14E2AEF915": "Linux /home",
    "4F68BCE3-E8CD-4DB1-96E7-FBCAF984B709": "Linux root (x86-64)",
    "48465300-0000-11AA-AA11-00306543ECAC": "Apple HFS+",
    "7C3457EF-0000-11AA-AA11-00306543ECAC": "Apple APFS",
    "426F6F74-0000-11AA-AA11-00306543ECAC": "Apple boot",
    "516E7CB4-6ECF-11D6-8FF8-00022D09712B": "FreeBSD UFS",
    "516E7CBA-6ECF-11D6-8FF8-00022D09712B": "FreeBSD ZFS",
    "6A898CC3-1DD2-11B2-99A6-080020736631": "Solaris /usr or Apple ZFS"}

GPT_ATTRIBUTE_BITS = {0: "required by platform", 1: "no block I/O protocol",
                      2: "legacy BIOS bootable", 60: "read-only", 61: "shadow copy",
                      62: "hidden", 63: "no automount"}


def decode_chs(raw: bytes) -> dict:
    return {"head": raw[0], "sector": raw[1] & 0x3F, "cylinder": ((raw[1] & 0xC0) << 2) | raw[2]}


def decode_mbr(sector: bytes, sector_size: int = 512) -> dict | None:
    """Decode a master boot record; None when the 0x55AA signature is absent."""
    if len(sector) < 512 or sector[510:512] != b"\x55\xaa":
        return None
    partitions, valid = [], True
    for index in range(4):
        entry = sector[446 + index * 16: 462 + index * 16]
        status, ptype = entry[0], entry[4]
        lba, count = struct.unpack("<II", entry[8:16])
        if status not in (0x00, 0x80):
            valid = False
        if ptype == 0 and lba == 0 and count == 0:
            continue
        partitions.append({
            "index": index + 1, "active": status == 0x80, "status_byte": status,
            "type_code": f"0x{ptype:02X}", "type": MBR_TYPES.get(ptype, "Unknown"),
            "chs_start": decode_chs(entry[1:4]), "chs_end": decode_chs(entry[5:8]),
            "start_lba": lba, "sector_count": count,
            "start_offset": lba * sector_size, "size_bytes": count * sector_size,
            "size_human": human_size(count * sector_size), "raw": entry.hex()})
    boot_code = sector[:440]
    return {
        "valid_partition_table": valid, "signature": "55AA",
        "disk_signature": f"0x{struct.unpack('<I', sector[440:444])[0]:08X}",
        "boot_code_present": any(boot_code), "boot_code_sha256": hashlib.sha256(boot_code).hexdigest(),
        "protective": any(p["type_code"] == "0xEE" for p in partitions),
        "partitions": partitions}


def _guid(raw: bytes) -> str:
    return str(uuid.UUID(bytes_le=raw)).upper()


def decode_gpt(source: RawSource, sector_size: int) -> dict | None:
    """Decode and CRC-verify the primary GPT header and entry array."""
    header = source.read_at(sector_size, 512)
    if header[:8] != b"EFI PART":
        return None
    (revision, header_size, header_crc, _, current, backup, first, last) = struct.unpack(
        "<IIIIQQQQ", header[8:56])
    result = {"revision": f"{revision >> 16}.{revision & 0xFFFF}", "header_size": header_size,
              "current_lba": current, "backup_lba": backup, "first_usable_lba": first,
              "last_usable_lba": last, "disk_guid": _guid(header[56:72]), "partitions": [],
              "problems": []}
    if not 92 <= header_size <= 512:
        result["problems"].append("Header size is outside 92..512 bytes.")
        return result
    zeroed = header[:16] + b"\x00\x00\x00\x00" + header[20:header_size]
    result["header_crc32_ok"] = zlib.crc32(zeroed) & 0xFFFFFFFF == header_crc
    entries_lba, count, entry_size, entries_crc = struct.unpack("<QIII", header[72:92])
    result.update(entries_lba=entries_lba, entry_count=count, entry_size=entry_size)
    if not result["header_crc32_ok"]:
        result["problems"].append("Primary GPT header CRC32 does not match.")
    if entry_size < 128 or entry_size % 8 or count * entry_size > GPT_MAX_ENTRY_BYTES:
        result["problems"].append("Entry array geometry is implausible; entries not decoded.")
        return result
    array = source.read_at(entries_lba * sector_size, count * entry_size)
    result["entries_crc32_ok"] = len(array) == count * entry_size and \
        zlib.crc32(array) & 0xFFFFFFFF == entries_crc
    if not result["entries_crc32_ok"]:
        result["problems"].append("Partition entry array CRC32 does not match.")
    for index in range(len(array) // entry_size):
        raw = array[index * entry_size:(index + 1) * entry_size]
        if not any(raw[:16]):
            continue
        first_lba, last_lba, attrs = struct.unpack("<QQQ", raw[32:56])
        type_guid = _guid(raw[:16])
        size = (last_lba - first_lba + 1) * sector_size if last_lba >= first_lba else 0
        result["partitions"].append({
            "index": index + 1, "type_guid": type_guid,
            "type": GPT_TYPES.get(type_guid, "Unknown"), "unique_guid": _guid(raw[16:32]),
            "start_lba": first_lba, "end_lba": last_lba, "start_offset": first_lba * sector_size,
            "size_bytes": size, "size_human": human_size(size),
            "attributes": f"0x{attrs:016X}",
            "attribute_flags": [name for bit, name in GPT_ATTRIBUTE_BITS.items() if attrs >> bit & 1],
            "name": raw[56:entry_size].decode("utf-16le", "replace").split("\x00")[0]})
    last_lba_of_disk = source.size // sector_size - 1
    backup_header = source.read_at(backup * sector_size, 8) if 0 < backup <= last_lba_of_disk else b""
    result["backup_header_present"] = backup_header == b"EFI PART"
    if not result["backup_header_present"]:
        result["problems"].append("Backup GPT header not found at the recorded location.")
    return result


def detect_sector_size(source: RawSource) -> int:
    for size in (512, 4096):
        if source.read_at(size, 8) == b"EFI PART":
            return size
    if os.name != "nt" and source._is_device:
        try:
            import fcntl
            buf = bytearray(4)
            fcntl.ioctl(source._file.fileno(), 0x1268, buf)  # BLKSSZGET (read-only query)
            value = struct.unpack("i", bytes(buf))[0]
            if value in (512, 1024, 2048, 4096):
                return value
        except OSError:
            pass
    return 512


# --------------------------------------------------------------- filesystems

EXT_COMPAT = {0x1: "dir_prealloc", 0x2: "imagic_inodes", 0x4: "has_journal", 0x8: "ext_attr",
              0x10: "resize_inode", 0x20: "dir_index"}
EXT_INCOMPAT = {0x1: "compression", 0x2: "filetype", 0x4: "needs_recovery", 0x8: "journal_dev",
                0x10: "meta_bg", 0x40: "extents", 0x80: "64bit", 0x100: "mmp", 0x200: "flex_bg",
                0x400: "ea_inode", 0x1000: "dirdata", 0x2000: "csum_seed", 0x4000: "largedir",
                0x8000: "inline_data", 0x10000: "encrypt"}
EXT_RO_COMPAT = {0x1: "sparse_super", 0x2: "large_file", 0x4: "btree_dir", 0x8: "huge_file",
                 0x10: "gdt_csum", 0x20: "dir_nlink", 0x40: "extra_isize", 0x100: "quota",
                 0x200: "bigalloc", 0x400: "metadata_csum"}


def _flags(value: int, names: dict) -> list[str]:
    return [name for bit, name in names.items() if value & bit]


def _text(raw: bytes) -> str:
    return raw.split(b"\x00")[0].decode("utf-8", "replace").strip()


def _fat(head: bytes) -> dict | None:
    if len(head) < 512 or head[510:512] != b"\x55\xaa":
        return None
    bps, spc, reserved, fats, root_entries, tot16 = struct.unpack("<HBHBHH", head[11:21])
    fat16, tot32 = struct.unpack("<H", head[22:24])[0], struct.unpack("<I", head[32:36])[0]
    if bps not in (512, 1024, 2048, 4096) or spc == 0 or spc & (spc - 1) or not reserved or not fats:
        return None
    is32 = head[82:87] == b"FAT32"
    fat_size = struct.unpack("<I", head[36:40])[0] if is32 else fat16
    total = tot16 or tot32
    if not fat_size or not total:
        return None
    root_sectors = (root_entries * 32 + bps - 1) // bps
    clusters = (total - (reserved + fats * fat_size + root_sectors)) // spc
    if clusters < 0:
        return None
    if is32:
        kind = "FAT32"
    elif root_entries and clusters < 4085:
        kind = "FAT12"
    elif root_entries and clusters < 65525:
        kind = "FAT16"
    else:
        return None
    base = 67 if kind == "FAT32" else 39
    return {"type": kind, "details": {
        "oem_name": _text(head[3:11]), "bytes_per_sector": bps, "sectors_per_cluster": spc,
        "cluster_bytes": bps * spc, "reserved_sectors": reserved, "fat_count": fats,
        "total_sectors": total, "cluster_count": clusters, "media_descriptor": f"0x{head[21]:02X}",
        "volume_serial": f"{struct.unpack('<I', head[base:base + 4])[0]:08X}",
        "volume_label": _text(head[base + 4:base + 15]), "capacity_bytes": total * bps}}


def detect_filesystem(source: RawSource, offset: int = 0) -> list[dict]:
    """Return every filesystem/container signature found at ``offset``."""
    def rd(rel: int, count: int) -> bytes:
        return source.read_at(offset + rel, count)

    head = rd(0, 4096)
    found = []
    if len(head) < 512:
        return found
    if head[3:11] == b"NTFS    ":
        bps, spc = struct.unpack("<HB", head[11:14])
        total, mft, mirror = struct.unpack("<QQQ", head[40:64])
        record = struct.unpack("b", head[64:65])[0]
        found.append({"type": "NTFS", "details": {
            "bytes_per_sector": bps, "sectors_per_cluster": spc, "cluster_bytes": bps * spc,
            "total_sectors": total, "capacity_bytes": total * bps, "mft_cluster": mft,
            "mft_mirror_cluster": mirror,
            "file_record_bytes": 2 ** -record if record < 0 else record * bps * spc,
            "volume_serial": f"{struct.unpack('<Q', head[72:80])[0]:016X}"}})
    if head[3:11] == b"EXFAT   ":
        (vol_len, fat_off, fat_len, heap_off, clusters, root) = struct.unpack(
            "<QIIIII", head[72:100])
        found.append({"type": "exFAT", "details": {
            "partition_offset_sectors": struct.unpack("<Q", head[64:72])[0],
            "volume_length_sectors": vol_len, "fat_offset": fat_off, "fat_length": fat_len,
            "cluster_heap_offset": heap_off, "cluster_count": clusters, "root_cluster": root,
            "volume_serial": f"{struct.unpack('<I', head[100:104])[0]:08X}",
            "revision": f"{head[105]}.{head[104]:02d}", "bytes_per_sector": 1 << head[108],
            "sectors_per_cluster": 1 << head[109],
            "capacity_bytes": vol_len * (1 << head[108])}})
    if head[3:11] not in (b"NTFS    ", b"EXFAT   "):
        fat = _fat(head)
        if fat:
            found.append(fat)
    if head[3:11] == b"-FVE-FS-":
        found.append({"type": "BitLocker", "details": {"note": "Encrypted volume; contents are not readable."}})
    if head[3:7] == b"ReFS":
        found.append({"type": "ReFS", "details": {}})
    sb = rd(1024, 1024)
    if len(sb) >= 264 and struct.unpack("<H", sb[56:58])[0] == 0xEF53:
        inodes, blocks_lo, _, _, _, _, log_bs = struct.unpack("<IIIIIII", sb[:28])
        per_group, _, inodes_per_group = struct.unpack("<III", sb[32:44])
        compat, incompat, ro = struct.unpack("<III", sb[92:104])
        block = 1024 << log_bs
        blocks = blocks_lo | (struct.unpack("<I", sb[336:340])[0] << 32 if incompat & 0x80 else 0)
        ext4 = bool(incompat & 0x240 or ro & 0x68)
        kind = "ext4" if ext4 else "ext3" if compat & 0x4 else "ext2"
        found.append({"type": kind, "details": {
            "block_bytes": block, "block_count": blocks, "capacity_bytes": blocks * block,
            "inode_count": inodes, "blocks_per_group": per_group, "inodes_per_group": inodes_per_group,
            "uuid": str(uuid.UUID(bytes=sb[104:120])), "label": _text(sb[120:136]),
            "last_mounted": _text(sb[136:200]), "clean": bool(struct.unpack("<H", sb[58:60])[0] & 1),
            "compat": _flags(compat, EXT_COMPAT), "incompat": _flags(incompat, EXT_INCOMPAT),
            "ro_compat": _flags(ro, EXT_RO_COMPAT)}})
    if head[:4] == b"XFSB":
        found.append({"type": "XFS", "details": {
            "block_bytes": struct.unpack(">I", head[4:8])[0],
            "block_count": struct.unpack(">Q", head[8:16])[0],
            "capacity_bytes": struct.unpack(">I", head[4:8])[0] * struct.unpack(">Q", head[8:16])[0],
            "uuid": str(uuid.UUID(bytes=head[32:48])), "label": _text(head[108:120])}})
    btrfs = rd(0x10000, 0x200)
    if len(btrfs) >= 0x200 and btrfs[0x40:0x48] == b"_BHRfS_M":
        total, used = struct.unpack("<QQ", btrfs[0x70:0x80])
        found.append({"type": "Btrfs", "details": {
            "fsid": str(uuid.UUID(bytes=btrfs[0x20:0x30])), "capacity_bytes": total,
            "bytes_used": used, "sector_bytes": struct.unpack("<I", btrfs[0x90:0x94])[0],
            "node_bytes": struct.unpack("<I", btrfs[0x94:0x98])[0],
            "device_count": struct.unpack("<Q", btrfs[0x88:0x90])[0],
            "label": _text(btrfs[0x12B:0x22B]) if len(btrfs) >= 0x22B else ""}})
    iso = rd(0x8000, 0x90)
    if len(iso) >= 0x88 and iso[1:6] == b"CD001":
        blocks, = struct.unpack("<I", iso[80:84])
        block_size, = struct.unpack("<H", iso[128:130])
        found.append({"type": "ISO 9660", "details": {
            "volume_id": _text(iso[40:72]), "block_bytes": block_size,
            "block_count": blocks, "capacity_bytes": blocks * block_size}})
    if sb[:2] in (b"H+", b"HX") and len(sb) >= 2:
        found.append({"type": "HFS+" if sb[:2] == b"H+" else "HFSX", "details": {}})
    if head[32:36] == b"NXSB":
        block, count = struct.unpack("<IQ", head[36:48])
        found.append({"type": "APFS container", "details": {
            "block_bytes": block, "block_count": count, "capacity_bytes": block * count}})
    if head[:6] == b"LUKS\xba\xbe":
        found.append({"type": "LUKS", "details": {
            "version": struct.unpack(">H", head[6:8])[0],
            "note": "Encrypted container; contents are not readable."}})
    if head[4086:4096] in (b"SWAPSPACE2", b"SWAP-SPACE"):
        found.append({"type": "Linux swap", "details": {}})
    if b"LABELONE" in head[:2048]:
        found.append({"type": "LVM2 physical volume", "details": {}})
    if len(head) >= 4100 and struct.unpack("<I", head[4096:4100])[0] == 0xA92B4EFC:
        found.append({"type": "Linux md RAID (v1.2)", "details": {}})
    return found


# -------------------------------------------------------------- full analysis

def analyze(source: RawSource) -> dict:
    sector = detect_sector_size(source)
    first = source.read_at(0, 512)
    mbr = decode_mbr(first, sector)
    gpt = decode_gpt(source, sector)
    scheme = "gpt" if gpt else "mbr" if mbr else "none"
    partitions = []
    if gpt:
        partitions = [dict(p) for p in gpt["partitions"]]
    elif mbr:
        partitions = [dict(p) for p in mbr["partitions"] if p["type_code"] not in ("0x05", "0x0F", "0x85")]
    for part in partitions:
        part["filesystems"] = detect_filesystem(source, part["start_offset"]) \
            if part["start_offset"] < source.size else []
    sample = source.read_at(0, MAX_SCAN_BYTES)
    entropy = shannon_entropy(sample)
    return {
        "target": source.path, "size_bytes": source.size, "size_human": human_size(source.size),
        "sector_size": sector, "sector_count": source.size // sector, "scheme": scheme,
        "mbr": mbr, "gpt": gpt, "partitions": partitions,
        "whole_device_filesystems": detect_filesystem(source, 0),
        "first_sector_sha256": hashlib.sha256(first).hexdigest(),
        "first_mib_entropy": entropy, "first_mib_class": classify_entropy(entropy),
        "first_sector_hex": format_hex(first, 0, 16), "read_only": True}

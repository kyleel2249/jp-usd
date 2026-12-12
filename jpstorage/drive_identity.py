"""Decode what a drive reports about itself: identity, capacity, capabilities, health.

Pure decoders (ATA IDENTIFY, ATA SMART, SCSI INQUIRY, NVMe Identify Controller,
NVMe SMART/Health log) turn the raw bytes a drive returns into named fields.
Acquisition is strictly read-only and limited to a fixed whitelist of
non-mutating commands: ATA IDENTIFY / SMART READ DATA / SMART READ THRESHOLDS,
SCSI INQUIRY, NVMe Identify and Get Log Page (SMART). No write, erase, format,
sanitize, security-set or firmware command can be issued from this module.
"""
from __future__ import annotations

import json
import os
import re
import struct
import subprocess
from pathlib import Path

from .drive_inspector import InspectError, human_size, validate_target

ATA_PASS_THROUGH_16 = 0x85
ATA_READ_ONLY_COMMANDS = {(0xEC, 0x00), (0xB0, 0xD0), (0xB0, 0xD1)}  # IDENTIFY, SMART data, thresholds
NVME_READ_ONLY_OPCODES = {0x06, 0x02}  # Identify, Get Log Page


# ------------------------------------------------------------ ATA IDENTIFY

def _word(data: bytes, index: int) -> int:
    return struct.unpack_from("<H", data, index * 2)[0]


def _ata_string(data: bytes, first: int, last: int) -> str:
    out = bytearray()
    for index in range(first, last + 1):
        out += data[index * 2 + 1:index * 2 + 2] + data[index * 2:index * 2 + 1]
    return out.decode("ascii", "replace").strip("\x00 ").strip()


ATA_MAJOR = {1: "ATA-1", 2: "ATA-2", 3: "ATA-3", 4: "ATA/ATAPI-4", 5: "ATA/ATAPI-5",
             6: "ATA/ATAPI-6", 7: "ATA/ATAPI-7", 8: "ATA8-ACS", 9: "ACS-2", 10: "ACS-3", 11: "ACS-4"}


def decode_ata_identify(data: bytes) -> dict:
    """Decode the 512-byte ATA IDENTIFY DEVICE response."""
    if len(data) != 512:
        raise InspectError("ATA IDENTIFY data must be exactly 512 bytes.")
    checksum_present = data[510] == 0xA5
    w = lambda i: _word(data, i)  # noqa: E731
    lba48 = bool(w(83) >> 14 == 1 and w(83) & 0x0400)
    sectors = (w(100) | w(101) << 16 | w(102) << 32 | w(103) << 48) if lba48 else \
        (w(60) | w(61) << 16)
    logical = 512
    physical_ratio = 1
    if w(106) >> 14 == 1:
        if w(106) & 0x1000:
            logical = (w(117) | w(118) << 16) * 2
        if w(106) & 0x2000:
            physical_ratio = 1 << (w(106) & 0xF)
    rotation = w(217)
    major = next((ATA_MAJOR[bit] for bit in range(11, 0, -1) if w(80) >> bit & 1), "unknown")
    sata = w(76)
    speeds = [name for bit, name in ((1, "SATA 1.5 Gb/s"), (2, "SATA 3 Gb/s"), (3, "SATA 6 Gb/s")) if sata >> bit & 1]
    sec = w(128)
    supported = lambda word, bit: bool(w(word) >> bit & 1)  # noqa: E731
    return {
        "interface": "ATA/SATA", "model": _ata_string(data, 27, 46),
        "serial": _ata_string(data, 10, 19), "firmware": _ata_string(data, 23, 26),
        "ata_major_version": major, "logical_sector_bytes": logical,
        "physical_sector_bytes": logical * physical_ratio, "sector_count": sectors,
        "capacity_bytes": sectors * logical, "capacity_human": human_size(sectors * logical),
        "addressing": "LBA48" if lba48 else "LBA28",
        "media": "SSD / non-rotating" if rotation == 1 else
                 f"HDD {rotation} RPM" if 0x0401 <= rotation <= 0xFFFE else "rotation not reported",
        "sata_speeds": speeds or ["not reported"],
        "capabilities": {
            "lba": supported(49, 9), "dma": supported(49, 8), "ncq": supported(76, 8),
            "smart": supported(82, 0), "smart_enabled": supported(85, 0),
            "security_feature_set": supported(82, 1), "power_management": supported(82, 3),
            "write_cache": supported(82, 5), "write_cache_enabled": supported(85, 5),
            "read_look_ahead": supported(82, 6), "read_look_ahead_enabled": supported(85, 6),
            "apm": supported(83, 3), "puis": supported(83, 5), "lba48": lba48,
            "trim_dsm": bool(w(169) & 1), "removable_media_feature": supported(82, 2)},
        "security_state": {
            "supported": bool(sec & 1), "enabled": bool(sec >> 1 & 1), "locked": bool(sec >> 2 & 1),
            "frozen": bool(sec >> 3 & 1), "enhanced_erase_supported": bool(sec >> 5 & 1)},
        "checksum_valid": (sum(data) & 0xFF == 0) if checksum_present else None}


# --------------------------------------------------------------- ATA SMART

SMART_NAMES = {
    1: "Raw read error rate", 2: "Throughput performance", 3: "Spin-up time", 4: "Start/stop count",
    5: "Reallocated sector count", 7: "Seek error rate", 8: "Seek time performance",
    9: "Power-on hours", 10: "Spin retry count", 11: "Calibration retry count",
    12: "Power cycle count", 171: "Program fail count", 172: "Erase fail count",
    173: "Wear leveling count", 174: "Unexpected power loss count", 177: "Wear range delta",
    179: "Used reserved block count", 181: "Program fail count (total)", 182: "Erase fail count",
    183: "Runtime bad block", 184: "End-to-end error", 187: "Reported uncorrectable errors",
    188: "Command timeout", 190: "Airflow temperature", 191: "G-sense error rate",
    192: "Power-off retract count", 193: "Load cycle count", 194: "Temperature",
    195: "Hardware ECC recovered", 196: "Reallocation event count", 197: "Current pending sector",
    198: "Offline uncorrectable", 199: "UDMA CRC error count", 200: "Write error rate",
    202: "Percentage of life used", 231: "SSD life left", 232: "Available reserved space",
    233: "Media wearout indicator", 241: "Total LBAs written", 242: "Total LBAs read"}
SMART_CRITICAL = {5, 10, 184, 187, 188, 196, 197, 198}


def decode_smart_attributes(data: bytes, thresholds: bytes | None = None) -> dict:
    """Decode the 512-byte SMART READ DATA block (30 attributes of 12 bytes)."""
    if len(data) != 512:
        raise InspectError("SMART data must be exactly 512 bytes.")
    limits = {}
    if thresholds and len(thresholds) == 512:
        for i in range(30):
            entry = thresholds[2 + i * 12: 14 + i * 12]
            if entry[0]:
                limits[entry[0]] = entry[1]
    attributes, warnings = [], []
    for i in range(30):
        entry = data[2 + i * 12: 14 + i * 12]
        attr_id = entry[0]
        if not attr_id:
            continue
        flags = struct.unpack("<H", entry[1:3])[0]
        raw = int.from_bytes(entry[5:11], "little")
        item = {"id": attr_id, "name": SMART_NAMES.get(attr_id, "Vendor specific"),
                "pre_fail": bool(flags & 1), "current": entry[3], "worst": entry[4],
                "raw": raw, "raw_hex": entry[5:11][::-1].hex().upper()}
        if attr_id in limits:
            item["threshold"] = limits[attr_id]
            item["failing"] = limits[attr_id] > 0 and entry[3] <= limits[attr_id]
            if item["failing"]:
                warnings.append(f"Attribute {attr_id} ({item['name']}) is at or below its threshold.")
        if attr_id in (194, 190):
            item["celsius"] = raw & 0xFF
        if attr_id == 9:
            item["hours"] = raw & 0xFFFFFFFF
        if attr_id in SMART_CRITICAL and raw:
            warnings.append(f"Attribute {attr_id} ({item['name']}) raw value is {raw}.")
        attributes.append(item)
    return {"revision": struct.unpack("<H", data[:2])[0], "attributes": attributes,
            "warnings": warnings, "checksum_valid": sum(data) & 0xFF == 0}


# ------------------------------------------------------------- SCSI INQUIRY

SCSI_TYPES = {0: "Direct-access (disk)", 1: "Sequential-access (tape)", 5: "CD/DVD", 7: "Optical memory",
              0x0C: "Storage array controller", 0x0D: "Enclosure services", 0x0E: "Simplified direct-access"}


def decode_scsi_inquiry(data: bytes) -> dict:
    if len(data) < 36:
        raise InspectError("SCSI INQUIRY data must be at least 36 bytes.")
    return {"interface": "SCSI/SAS/USB-mass-storage",
            "device_type": SCSI_TYPES.get(data[0] & 0x1F, f"type 0x{data[0] & 0x1F:02X}"),
            "removable": bool(data[1] & 0x80), "scsi_version": data[2],
            "vendor": data[8:16].decode("ascii", "replace").strip(),
            "model": data[16:32].decode("ascii", "replace").strip(),
            "firmware": data[32:36].decode("ascii", "replace").strip()}


# ---------------------------------------------------------------- NVMe

NVME_OACS = {0: "security send/receive", 1: "format NVM", 2: "firmware download/commit",
             3: "namespace management", 4: "device self-test", 5: "directives", 6: "NVMe-MI",
             7: "virtualization management", 8: "doorbell buffer config"}
NVME_ONCS = {0: "compare", 1: "write uncorrectable", 2: "dataset management (TRIM)",
             3: "write zeroes", 4: "save/select", 5: "reservations", 6: "timestamp", 7: "verify"}
NVME_CRITICAL = {0: "available spare below threshold", 1: "temperature out of range",
                 2: "reliability degraded", 3: "media placed in read-only mode",
                 4: "volatile memory backup failed", 5: "persistent memory region read-only"}


def _u128(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset:offset + 16], "little")


def decode_nvme_identify_controller(data: bytes) -> dict:
    if len(data) != 4096:
        raise InspectError("NVMe Identify Controller data must be exactly 4096 bytes.")
    oacs, oncs = struct.unpack_from("<H", data, 256)[0], struct.unpack_from("<H", data, 520)[0]
    version = struct.unpack_from("<I", data, 80)[0]
    total_cap = _u128(data, 280)
    return {
        "interface": "NVMe", "pci_vendor_id": f"0x{struct.unpack_from('<H', data, 0)[0]:04X}",
        "pci_subsystem_vendor_id": f"0x{struct.unpack_from('<H', data, 2)[0]:04X}",
        "serial": data[4:24].decode("ascii", "replace").strip(),
        "model": data[24:64].decode("ascii", "replace").strip(),
        "firmware": data[64:72].decode("ascii", "replace").strip(),
        "ieee_oui": data[73:76][::-1].hex().upper(),
        "nvme_version": f"{version >> 16}.{version >> 8 & 0xFF}.{version & 0xFF}",
        "controller_id": struct.unpack_from("<H", data, 78)[0],
        "max_data_transfer_pages_log2": data[77], "namespace_count": struct.unpack_from("<I", data, 516)[0],
        "total_capacity_bytes": total_cap or None,
        "total_capacity_human": human_size(total_cap) if total_cap else "not reported",
        "admin_commands": [name for bit, name in NVME_OACS.items() if oacs >> bit & 1],
        "nvm_commands": [name for bit, name in NVME_ONCS.items() if oncs >> bit & 1],
        "volatile_write_cache": bool(data[525] & 1), "firmware_slots": (data[260] >> 1) & 7,
        "power_states": data[263] + 1}


def decode_nvme_smart(data: bytes) -> dict:
    if len(data) != 512:
        raise InspectError("NVMe SMART log must be exactly 512 bytes.")
    kelvin = struct.unpack_from("<H", data, 1)[0]
    warning = data[0]
    units = lambda off: _u128(data, off) * 512000  # noqa: E731 (data units are 1000 x 512 bytes)
    return {
        "critical_warning": warning,
        "critical_warnings": [name for bit, name in NVME_CRITICAL.items() if warning >> bit & 1],
        "temperature_celsius": kelvin - 273 if kelvin else None,
        "available_spare_percent": data[3], "available_spare_threshold_percent": data[4],
        "percentage_used": data[5], "data_read_bytes": units(32), "data_written_bytes": units(48),
        "host_read_commands": _u128(data, 64), "host_write_commands": _u128(data, 80),
        "controller_busy_minutes": _u128(data, 96), "power_cycles": _u128(data, 112),
        "power_on_hours": _u128(data, 128), "unsafe_shutdowns": _u128(data, 144),
        "media_and_integrity_errors": _u128(data, 160), "error_log_entries": _u128(data, 176),
        "warning_temp_minutes": struct.unpack_from("<I", data, 192)[0],
        "critical_temp_minutes": struct.unpack_from("<I", data, 196)[0]}


# ------------------------------------------------ Linux read-only passthrough

def _require_linux_block(path: str) -> str:
    path = validate_target(path)
    if not path.startswith("/dev/") or not os.path.exists("/sys/block"):
        raise InspectError("Drive passthrough identity needs a Linux /dev block device.")
    return path


def _sg_io(path: str, cdb: bytes, length: int) -> bytes:  # pragma: no cover - needs hardware
    import ctypes
    import fcntl

    class SgIoHdr(ctypes.Structure):
        _fields_ = [("interface_id", ctypes.c_int), ("dxfer_direction", ctypes.c_int),
                    ("cmd_len", ctypes.c_ubyte), ("mx_sb_len", ctypes.c_ubyte),
                    ("iovec_count", ctypes.c_ushort), ("dxfer_len", ctypes.c_uint),
                    ("dxferp", ctypes.c_void_p), ("cmdp", ctypes.c_void_p),
                    ("sbp", ctypes.c_void_p), ("timeout", ctypes.c_uint), ("flags", ctypes.c_uint),
                    ("pack_id", ctypes.c_int), ("usr_ptr", ctypes.c_void_p),
                    ("status", ctypes.c_ubyte), ("masked_status", ctypes.c_ubyte),
                    ("msg_status", ctypes.c_ubyte), ("sb_len_wr", ctypes.c_ubyte),
                    ("host_status", ctypes.c_ushort), ("driver_status", ctypes.c_ushort),
                    ("resid", ctypes.c_int), ("duration", ctypes.c_uint), ("info", ctypes.c_uint)]

    buffer = ctypes.create_string_buffer(length)
    sense = ctypes.create_string_buffer(32)
    command = ctypes.create_string_buffer(bytes(cdb), len(cdb))
    header = SgIoHdr(interface_id=ord("S"), dxfer_direction=-3, cmd_len=len(cdb), mx_sb_len=32,
                     dxfer_len=length, dxferp=ctypes.addressof(buffer),
                     cmdp=ctypes.addressof(command), sbp=ctypes.addressof(sense), timeout=10000)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        fcntl.ioctl(fd, 0x2285, header)  # SG_IO
    except OSError as exc:
        raise InspectError(f"Drive rejected the request: {exc.strerror or exc}") from exc
    finally:
        os.close(fd)
    if header.status or header.host_status or header.driver_status & 0x07:
        raise InspectError("The drive or its bridge did not accept the read-only query.")
    return buffer.raw


def ata_read(path: str, command: int, feature: int = 0) -> bytes:
    """Issue one whitelisted, data-in ATA command through SCSI ATA PASS-THROUGH(16)."""
    if (command, feature) not in ATA_READ_ONLY_COMMANDS:
        raise InspectError("Only read-only ATA identity and SMART read commands are permitted.")
    path = _require_linux_block(path)
    cdb = bytearray(16)
    cdb[0], cdb[1], cdb[2] = ATA_PASS_THROUGH_16, 4 << 1, 0x0E  # PIO data-in, from device, count in sectors
    cdb[4], cdb[6], cdb[13], cdb[14] = feature, 1, 0x40, command
    if command == 0xB0:
        cdb[10], cdb[12] = 0x4F, 0xC2  # SMART signature
    return _sg_io(path, bytes(cdb), 512)


def scsi_inquiry(path: str) -> bytes:
    path = _require_linux_block(path)
    return _sg_io(path, bytes([0x12, 0, 0, 0, 96, 0]), 96)


def nvme_admin_read(path: str, opcode: int, cdw10: int, length: int, nsid: int = 0) -> bytes:  # pragma: no cover
    """Issue one whitelisted NVMe admin read (Identify or Get Log Page)."""
    if opcode not in NVME_READ_ONLY_OPCODES:
        raise InspectError("Only NVMe Identify and Get Log Page are permitted.")
    import ctypes
    import fcntl

    class AdminCmd(ctypes.Structure):
        _fields_ = [("opcode", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("rsvd1", ctypes.c_ushort),
                    ("nsid", ctypes.c_uint), ("cdw2", ctypes.c_uint), ("cdw3", ctypes.c_uint),
                    ("metadata", ctypes.c_ulonglong), ("addr", ctypes.c_ulonglong),
                    ("metadata_len", ctypes.c_uint), ("data_len", ctypes.c_uint),
                    ("cdw10", ctypes.c_uint), ("cdw11", ctypes.c_uint), ("cdw12", ctypes.c_uint),
                    ("cdw13", ctypes.c_uint), ("cdw14", ctypes.c_uint), ("cdw15", ctypes.c_uint),
                    ("timeout_ms", ctypes.c_uint), ("result", ctypes.c_uint)]

    path = _require_linux_block(path)
    buffer = ctypes.create_string_buffer(length)
    cmd = AdminCmd(opcode=opcode, nsid=nsid, addr=ctypes.addressof(buffer), data_len=length,
                   cdw10=cdw10, timeout_ms=10000)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        fcntl.ioctl(fd, 0xC0484E41, cmd)  # NVME_IOCTL_ADMIN_CMD
    except OSError as exc:
        raise InspectError(f"Drive rejected the request: {exc.strerror or exc}") from exc
    finally:
        os.close(fd)
    return buffer.raw


# ------------------------------------------------------ OS-reported attributes

def _read_attr(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def sysfs_info(name: str, root: str = "/sys/block") -> dict:
    """Kernel-reported geometry and capability flags for one Linux block device."""
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.!-]{0,39}", name):
        raise InspectError("Invalid device name.")
    base = Path(root) / name
    if not base.is_dir():
        raise InspectError("Device not found.")
    num = lambda rel: (int(v) if (v := _read_attr(base / rel)) and v.isdigit() else None)  # noqa: E731
    sectors = num("size")
    discard = num("queue/discard_max_bytes")
    rotational = num("queue/rotational")
    return {
        "name": name, "interface": "Linux block layer",
        "vendor": _read_attr(base / "device/vendor"), "model": _read_attr(base / "device/model"),
        "firmware": _read_attr(base / "device/rev") or _read_attr(base / "device/firmware_rev"),
        "serial": _read_attr(base / "device/serial"),
        "capacity_bytes": sectors * 512 if sectors is not None else None,
        "capacity_human": human_size(sectors * 512) if sectors is not None else None,
        "logical_sector_bytes": num("queue/logical_block_size"),
        "physical_sector_bytes": num("queue/physical_block_size"),
        "media": None if rotational is None else "HDD (rotational)" if rotational else "SSD/flash (non-rotational)",
        "removable": bool(num("removable")), "read_only": bool(num("ro")),
        "trim_supported": bool(discard),
        "write_cache": _read_attr(base / "queue/write_cache"),
        "io_scheduler": _read_attr(base / "queue/scheduler"),
        "partitions": sorted(p.name for p in base.iterdir() if p.name.startswith(name) and p.is_dir())}


def list_linux_devices(root: str = "/sys/block") -> list[dict]:
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    skip = ("loop", "ram", "zram", "dm-")
    result = []
    for name in names:
        if name.startswith(skip):
            continue
        try:
            info = sysfs_info(name, root)
        except InspectError:
            continue
        info["path"] = f"/dev/{name}"
        result.append(info)
    return result


# ----------------------------------------------------------------- Windows

WINDOWS_SCRIPT = (
    "$ErrorActionPreference='SilentlyContinue';"
    "Get-PhysicalDisk | ForEach-Object {"
    "$r = $_ | Get-StorageReliabilityCounter;"
    "[pscustomobject]@{DeviceId=$_.DeviceId;FriendlyName=$_.FriendlyName;SerialNumber=$_.SerialNumber;"
    "MediaType=[string]$_.MediaType;BusType=[string]$_.BusType;Size=$_.Size;"
    "LogicalSectorSize=$_.LogicalSectorSize;PhysicalSectorSize=$_.PhysicalSectorSize;"
    "FirmwareVersion=$_.FirmwareVersion;HealthStatus=[string]$_.HealthStatus;"
    "OperationalStatus=[string]$_.OperationalStatus;SpindleSpeed=$_.SpindleSpeed;"
    "Usage=[string]$_.Usage;CanPool=$_.CanPool;Temperature=$r.Temperature;Wear=$r.Wear;"
    "PowerOnHours=$r.PowerOnHours;ReadErrorsTotal=$r.ReadErrorsTotal;"
    "WriteErrorsTotal=$r.WriteErrorsTotal}} | ConvertTo-Json -Depth 3")


def normalize_windows_disks(payload) -> list[dict]:
    """Normalise Get-PhysicalDisk JSON (a single object or an array)."""
    rows = [payload] if isinstance(payload, dict) else list(payload or [])
    result = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        device = str(row.get("DeviceId", ""))
        size = row.get("Size")
        spindle = row.get("SpindleSpeed")
        result.append({
            "path": rf"\\.\PhysicalDrive{device}" if device.isdigit() else None,
            "model": row.get("FriendlyName"), "serial": (row.get("SerialNumber") or "").strip() or None,
            "firmware": row.get("FirmwareVersion"), "interface": row.get("BusType"),
            "media": row.get("MediaType"), "capacity_bytes": size,
            "capacity_human": human_size(size) if isinstance(size, int) else None,
            "logical_sector_bytes": row.get("LogicalSectorSize"),
            "physical_sector_bytes": row.get("PhysicalSectorSize"),
            "rotation_rpm": spindle if isinstance(spindle, int) and 0 < spindle < 0xFFFFFFFF else None,
            "health": row.get("HealthStatus"), "operational_status": row.get("OperationalStatus"),
            "usage": row.get("Usage"), "temperature_celsius": row.get("Temperature"),
            "wear_percent": row.get("Wear"), "power_on_hours": row.get("PowerOnHours"),
            "read_errors_total": row.get("ReadErrorsTotal"),
            "write_errors_total": row.get("WriteErrorsTotal")})
    return result


def list_windows_devices() -> list[dict]:  # pragma: no cover - needs Windows
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / \
        "WindowsPowerShell" / "v1.0" / "powershell.exe"
    try:
        run = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", WINDOWS_SCRIPT],
                             capture_output=True, text=True, timeout=60, check=True)
        return normalize_windows_disks(json.loads(run.stdout)) if run.stdout.strip() else []
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise InspectError(f"Windows disk query failed: {exc}") from exc


def list_devices() -> list[dict]:
    return list_windows_devices() if os.name == "nt" else list_linux_devices()


# ------------------------------------------------------------- orchestration

def identity(path: str) -> dict:
    """Best-effort identity/capability report; each source reports its own failure."""
    path = validate_target(path)
    report = {"target": path, "sources": {}, "errors": {}, "read_only": True}
    name = path.rsplit("/", 1)[-1]
    if os.name != "nt" and path.startswith("/dev/"):
        try:
            report["sources"]["kernel"] = sysfs_info(name)
        except InspectError as exc:
            report["errors"]["kernel"] = str(exc)
        if name.startswith("nvme"):
            try:
                report["sources"]["nvme_controller"] = decode_nvme_identify_controller(
                    nvme_admin_read(path, 0x06, 1, 4096))
                report["sources"]["nvme_smart"] = decode_nvme_smart(
                    nvme_admin_read(path, 0x02, (127 << 16) | 0x02, 512, 0xFFFFFFFF))
            except InspectError as exc:
                report["errors"]["nvme"] = str(exc)
        else:
            for label, task in (
                    ("ata_identify", lambda: decode_ata_identify(ata_read(path, 0xEC))),
                    ("ata_smart", lambda: decode_smart_attributes(
                        ata_read(path, 0xB0, 0xD0), ata_read(path, 0xB0, 0xD1))),
                    ("scsi_inquiry", lambda: decode_scsi_inquiry(scsi_inquiry(path)))):
                try:
                    report["sources"][label] = task()
                except InspectError as exc:
                    report["errors"][label] = str(exc)
    else:
        report["errors"]["passthrough"] = (
            "Raw identity passthrough is available for Linux block devices; "
            "use the device list for OS-reported Windows attributes.")
    return report

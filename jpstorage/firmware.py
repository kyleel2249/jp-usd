"""Guarded drive-firmware management: advisories, read-only inspection and vendor-image updates.

This module never edits or patches firmware. It can only hand an unmodified vendor image to
Windows' own firmware-update path (Update-StorageFirmware), and only when ALL of these hold:

* the service was started with --enable-firmware-updates,
* the image's SHA-256 matches the vendor-published value supplied by the operator,
* the drive is not a boot/system disk, is not a pool member, reports healthy and sits on a
  bus Windows can update (NVMe / SATA / SAS),
* the operator typed the exact confirmation phrase for that drive.

Every request is a dry run unless execute=true is sent. Nothing is ever flashed automatically.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
from pathlib import Path

SUPPORTED_BUS_TYPES = {"NVME", "SATA", "SAS", "ATA"}
MIN_IMAGE_BYTES = 1024
MAX_IMAGE_BYTES = 256 * 1024 * 1024
FLASH_TIMEOUT_SECONDS = 900
_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")
_flash_lock = threading.Lock()

_RESOLVE = r"""
$ErrorActionPreference = 'Stop'
$found = @(Get-PhysicalDisk | Where-Object { $_.SerialNumber -and $_.SerialNumber.Trim() -eq $env:JPUSD_SERIAL })
if ($found.Count -ne 1) { throw "Expected exactly one physical disk with the recorded serial number; found $($found.Count)." }
$pd = $found[0]
"""
INSPECT_SCRIPT = _RESOLVE + "$pd | Get-StorageFirmwareInformation | ConvertTo-Json -Depth 4 -Compress\n"
UPDATE_SCRIPT = _RESOLVE + r"""
if ($pd.FirmwareVersion -ne $env:JPUSD_CURRENT_FIRMWARE) { throw "Firmware version changed since the inventory was imported; re-import it first." }
$info = $pd | Get-StorageFirmwareInformation
if (-not $info.SupportsUpdate) { throw "This drive does not support firmware updates through Windows." }
if ($env:JPUSD_SLOT) { $slot = [int]$env:JPUSD_SLOT }
elseif ($info.SlotCount -eq 1) { $slot = [int]$info.ActiveSlotNumber }
else { throw "This drive has $($info.SlotCount) firmware slots; choose one explicitly (use Inspect to list them)." }
$pd | Update-StorageFirmware -ImagePath $env:JPUSD_IMAGE -SlotNumber $slot
"Update submitted to slot $slot. Power-cycle the drive or reboot if the vendor requires it."
"""


class FirmwareError(RuntimeError):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def sha256_file(path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def confirmation_phrase(unique_id: str) -> str:
    return f"FLASH {unique_id}"


class FirmwareCatalog:
    """Operator-maintained JSON: {"entries":[{"manufacturer","model","target_version","image_sha256","notes"}]}."""

    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        if not self.path.is_file():
            return [], None
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            entries = data.get("entries", []) if isinstance(data, dict) else data
            if not isinstance(entries, list):
                raise ValueError("entries must be a list")
            return [e for e in entries if isinstance(e, dict)], None
        except (OSError, ValueError) as exc:
            return [], f"Firmware catalog could not be read: {exc}"

    def advisory(self, drive) -> dict:
        base = {"unique_id": drive["unique_id"], "manufacturer": drive.get("manufacturer", ""),
                "model": drive.get("model", ""), "current_version": drive.get("firmware", "")}
        entries, error = self.load()
        if error:
            return {**base, "status": "catalog_invalid", "detail": error}
        if not entries:
            return {**base, "status": "no_catalog",
                    "detail": f"Add vendor targets to {self.path.name} to enable update advisories."}
        model = str(drive.get("model", "")).strip().casefold()
        maker = str(drive.get("manufacturer", "")).strip().casefold()
        match = next((e for e in entries
                      if str(e.get("model", "")).strip().casefold() == model
                      and (not e.get("manufacturer")
                           or str(e["manufacturer"]).strip().casefold() == maker)), None)
        if match is None:
            return {**base, "status": "no_entry"}
        current = str(drive.get("firmware", "")).strip()
        target = str(match.get("target_version", "")).strip()
        if not current:
            status = "unknown_firmware"
        else:
            status = "current" if current == target else "update_available"
        return {**base, "status": status, "target_version": target,
                "image_sha256": match.get("image_sha256"), "notes": match.get("notes", ""),
                "detail": "Versions are compared for equality only; confirm the target is newer "
                          "using the vendor's release notes before flashing."}


def plan_update(record: dict, image_path, expected_sha256) -> dict:
    """Pure safety review; never touches the drive."""
    blockers, warnings, image = [], [], None
    if record.get("is_boot") or record.get("is_system"):
        blockers.append("Boot and system drives are never flashed from this service.")
    if record.get("pool_id"):
        blockers.append("Drive is assigned to a pool; detach it before updating firmware.")
    if str(record.get("bus_type", "")).upper() not in SUPPORTED_BUS_TYPES:
        blockers.append("Bus type is not supported for Windows firmware updates (NVMe, SATA or SAS only).")
    if str(record.get("health", "")).casefold() not in {"healthy", "ok"}:
        blockers.append("Drive must report a positively healthy status.")
    if not str(record.get("serial", "")).strip():
        blockers.append("Drive has no recorded serial number, so it cannot be identified unambiguously.")
    if not isinstance(expected_sha256, str) or not _SHA256.match(expected_sha256.strip()):
        blockers.append("The vendor-published SHA-256 (64 hex characters) is required.")
        expected = None
    else:
        expected = expected_sha256.strip().lower()
    path = Path(str(image_path or ""))
    if not path.is_absolute():
        blockers.append("A full (absolute) path to the vendor firmware image is required.")
    elif path.is_symlink() or not path.is_file():
        blockers.append("Image must be an existing regular file (not a link).")
    else:
        size = path.stat().st_size
        if not MIN_IMAGE_BYTES <= size <= MAX_IMAGE_BYTES:
            blockers.append("Image size is outside the plausible firmware range.")
        else:
            actual = sha256_file(path)
            image = {"path": str(path), "size_bytes": size, "sha256": actual}
            if expected and actual != expected:
                blockers.append("Image SHA-256 does not match the vendor-published value.")
    warnings += [
        "Back up this drive's data first; a failed flash can make a drive unusable.",
        "Keep power stable for the whole update (AC power / UPS); an interruption can brick the drive.",
        "Only use an image published by the drive vendor for this exact model.",
        "Some drives apply the new firmware only after a power cycle or reboot.",
    ]
    return {"allowed": not blockers, "blockers": blockers, "warnings": warnings, "image": image,
            "current_version": record.get("firmware", ""), "confirmation_phrase": confirmation_phrase(record["unique_id"])}


def _powershell() -> str:
    root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    return str(root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")


def _default_runner(command, env, timeout):
    result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=timeout)
    return result.returncode, result.stdout, result.stderr


class FirmwareManager:
    def __init__(self, topology, catalog, audit=None, enabled=False, runner=None, require_windows=True):
        self.topology = topology
        self.catalog = catalog
        self.audit = audit
        self.enabled = bool(enabled)
        self.runner = runner or _default_runner
        self.require_windows = require_windows

    def _record(self, unique_id) -> dict:
        with self.topology._db() as db:
            row = db.execute("SELECT * FROM drives WHERE unique_id=?", (unique_id,)).fetchone()
        if row is None:
            raise FirmwareError("Unknown drive; import the inventory first.", 404)
        return dict(row)

    def _log(self, entry):
        if self.audit is not None:
            self.audit.append(entry)

    def _powershell_env(self, record, **extra):
        env = dict(os.environ)
        env.update({"JPUSD_SERIAL": str(record["serial"]).strip(),
                    "JPUSD_CURRENT_FIRMWARE": str(record["firmware"])})
        env.update({k: str(v) for k, v in extra.items() if v is not None})
        return env

    def _run_powershell(self, script, env, timeout):
        if self.require_windows and os.name != "nt":
            raise FirmwareError("Firmware operations run through Windows PowerShell and are only available on Windows.", 501)
        command = [_powershell(), "-NoProfile", "-NonInteractive", "-Command", script]
        try:
            return self.runner(command, env, timeout)
        except subprocess.TimeoutExpired:
            raise FirmwareError("The firmware command timed out; check the drive state before retrying.", 504)
        except OSError as exc:
            raise FirmwareError(f"Could not start PowerShell: {exc}", 500)

    def advisory(self, unique_id) -> dict:
        record = self._record(unique_id)
        result = self.catalog.advisory(record)
        result["updates_enabled"] = self.enabled
        return result

    def advisories(self) -> dict:
        drives = self.topology.drives()
        return {"updates_enabled": self.enabled,
                "advisories": [self.catalog.advisory(d) for d in drives]}

    def inspect(self, unique_id) -> dict:
        record = self._record(unique_id)
        code, out, err = self._run_powershell(INSPECT_SCRIPT, self._powershell_env(record), 60)
        if code != 0:
            raise FirmwareError((err or out or "Firmware inspection failed.").strip(), 502)
        try:
            return {"unique_id": unique_id, "firmware_information": json.loads(out)}
        except ValueError:
            return {"unique_id": unique_id, "raw": out.strip()}

    def apply(self, unique_id, image_path, expected_sha256=None, confirmation=None, slot=None,
              execute=False) -> dict:
        record = self._record(unique_id)
        if not expected_sha256:
            expected_sha256 = (self.catalog.advisory(record) or {}).get("image_sha256")
        if slot is not None and (isinstance(slot, bool) or not isinstance(slot, int) or not 1 <= slot <= 255):
            raise FirmwareError("slot must be an integer from 1 to 255.", 400)
        plan = plan_update(record, image_path, expected_sha256)
        if not execute:
            return {"dry_run": True, "updates_enabled": self.enabled, "plan": plan,
                    "message": "Dry run only; nothing was written to the drive."}
        if not self.enabled:
            raise FirmwareError("Firmware updates are disabled. Start the service with --enable-firmware-updates.", 403)
        if not plan["allowed"]:
            raise FirmwareError("Update blocked: " + "; ".join(plan["blockers"]), 409)
        if confirmation != confirmation_phrase(unique_id):
            raise FirmwareError("Typed confirmation does not match the required phrase for this drive.", 400)
        if not _flash_lock.acquire(blocking=False):
            raise FirmwareError("Another firmware update is already in progress.", 409)
        try:
            self._log({"action": "firmware_update_requested", "unique_id": unique_id,
                       "from_version": record["firmware"], "image_sha256": plan["image"]["sha256"], "slot": slot})
            env = self._powershell_env(record, JPUSD_IMAGE=plan["image"]["path"], JPUSD_SLOT=slot)
            try:
                code, out, err = self._run_powershell(UPDATE_SCRIPT, env, FLASH_TIMEOUT_SECONDS)
            except FirmwareError as exc:
                self._log({"action": "firmware_update_failed", "unique_id": unique_id, "error": str(exc)})
                raise
            ok = code == 0
            self._log({"action": "firmware_update_completed" if ok else "firmware_update_failed",
                       "unique_id": unique_id, "exit_code": code})
            if not ok:
                raise FirmwareError((err or out or "Firmware update failed.").strip(), 502)
            return {"dry_run": False, "submitted": True, "message": out.strip(),
                    "next_step": "Power-cycle or reboot if the vendor requires it, then re-import the inventory."}
        finally:
            _flash_lock.release()

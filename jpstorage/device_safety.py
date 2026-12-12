"""Fail-closed preflight policy for destructive storage and firmware workflows.

This module plans and validates operations; it deliberately does not issue raw
device writes, erase commands, or firmware update commands.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from hashlib import sha256
from pathlib import Path
from typing import Callable
import json
import math
import os
import time
import uuid

from .filelock import ProcessLock


class SafetyError(RuntimeError):
    pass


@dataclass(frozen=True)
class DeviceIdentity:
    unique_id: str
    serial: str
    manufacturer: str
    model: str
    firmware_revision: str
    capacity_bytes: int
    is_boot: bool = False
    is_system: bool = False
    contains_pagefile: bool = False
    contains_crashdump: bool = False
    contains_trading_data: bool = False
    mounted_system_volume: bool = False

    def validate(self) -> None:
        if not self.unique_id.strip() or not self.serial.strip():
            raise SafetyError("Stable device ID and serial are mandatory.")
        if self.capacity_bytes <= 0:
            raise SafetyError("Device capacity must be positive.")


@dataclass(frozen=True)
class BackupEvidence:
    manifest_path: str
    manifest_sha256: str
    verified: bool
    completed_unix: float
    device_unique_id: str


def verify_backup_evidence(evidence: BackupEvidence, target: DeviceIdentity,
                           max_age_seconds: int = 86400) -> dict:
    """Verify a backup manifest hash, device binding, age and verification marker."""
    target.validate()
    path = Path(evidence.manifest_path)
    if not path.is_file():
        raise SafetyError("Backup manifest is missing.")
    # Hash and parse the same bytes so the file cannot change between the two.
    raw = path.read_bytes()
    actual = sha256(raw).hexdigest()
    if actual.lower() != evidence.manifest_sha256.lower():
        raise SafetyError("Backup manifest hash mismatch.")
    if evidence.verified is not True:
        raise SafetyError("Backup has not been verified.")
    if evidence.device_unique_id != target.unique_id:
        raise SafetyError("Backup evidence is not bound to this exact device.")
    completed = evidence.completed_unix
    # NaN compares False against every bound, so require a finite number first.
    if (not isinstance(completed, (int, float)) or not math.isfinite(completed)
            or not 0 <= time.time() - completed <= max_age_seconds):
        raise SafetyError("Backup evidence is expired or has an invalid timestamp.")
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise SafetyError("Backup manifest is not valid JSON.") from exc
    if not isinstance(manifest, dict) or manifest.get("device_unique_id") != target.unique_id:
        raise SafetyError("Manifest device identity does not match target.")
    if manifest.get("verification_status") != "verified":
        raise SafetyError("Manifest does not declare verified backup contents.")
    return {"manifest_sha256": actual, "manifest": manifest}


def plan_destructive_operation(target: DeviceIdentity, operation: str,
                               evidence: BackupEvidence,
                               typed_identity_confirmation: str) -> dict:
    """Create an auditable plan only. No device handle is opened and no I/O occurs."""
    target.validate()
    allowed = {"erase", "partition-table-rebuild", "format", "capacity-test"}
    if operation not in allowed:
        raise SafetyError("Unsupported operation type.")
    if any((target.is_boot, target.is_system, target.contains_pagefile,
            target.contains_crashdump, target.contains_trading_data,
            target.mounted_system_volume)):
        raise SafetyError("Protected system, paging, crash-dump or trading device refused.")
    if typed_identity_confirmation != target.unique_id:
        raise SafetyError("Typed device identity confirmation does not match.")
    backup = verify_backup_evidence(evidence, target)
    return {
        "plan_id": str(uuid.uuid4()), "mode": "PLAN_ONLY", "operation": operation,
        "target": asdict(target), "backup": backup, "created_unix": time.time(),
        "execution_enabled": False,
        "note": "Preflight passed. This package does not execute raw-device mutations."
    }


def validate_firmware_package(*, target: DeviceIdentity, package_path: str,
                               package_sha256: str, manifest_path: str,
                               signature_verifier: Callable[[Path], bool]) -> dict:
    """Validate vendor/model/revision targeting and signed package evidence only."""
    target.validate()
    package = Path(package_path)
    manifest_file = Path(manifest_path)
    if not package.is_file() or not manifest_file.is_file():
        raise SafetyError("Firmware package or manifest is missing.")
    actual = sha256(package.read_bytes()).hexdigest()
    if actual.lower() != package_sha256.lower():
        raise SafetyError("Firmware package hash mismatch.")
    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SafetyError("Firmware manifest is invalid.") from exc
    if not isinstance(manifest, dict):
        raise SafetyError("Firmware manifest is invalid.")
    expected = (target.manufacturer.casefold(), target.model.casefold(),
                target.firmware_revision.casefold())
    declared = (str(manifest.get("manufacturer", "")).casefold(),
                str(manifest.get("model", "")).casefold(),
                str(manifest.get("from_revision", "")).casefold())
    if not all(declared) or declared != expected:
        raise SafetyError("Firmware package does not exactly match vendor, model and current revision.")
    if not manifest.get("to_revision"):
        raise SafetyError("Firmware target revision is missing.")
    if str(manifest.get("package_sha256", "")).lower() != actual:
        raise SafetyError("Manifest package digest does not match.")
    if manifest.get("recovery_method") in (None, "", "none"):
        raise SafetyError("Vendor recovery/rollback procedure is mandatory.")
    try:
        signature_ok = bool(signature_verifier(package))
    except Exception as exc:
        raise SafetyError("Signature verification failed.") from exc
    if not signature_ok:
        raise SafetyError("Firmware package signature is not trusted.")
    return {
        "status": "VALIDATED_NOT_FLASHED", "manufacturer": target.manufacturer,
        "model": target.model, "from_revision": target.firmware_revision,
        "to_revision": manifest["to_revision"], "package_sha256": actual,
        "execution_enabled": False
    }


class AuditChain:
    """Append-only hash-chained JSONL audit log with integrity verification."""
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = ProcessLock(str(self.path) + ".lock")

    def verify(self) -> dict:
        with self._lock:
            previous = "0" * 64
            entries = 0
            if not self.path.exists():
                return {"valid": True, "entries": 0, "last_hash": previous}
            try:
                for line in self.path.read_text(encoding="utf-8").splitlines():
                    record = json.loads(line)
                    if record.get("previous_hash") != previous:
                        return {"valid": False, "entries": entries, "last_hash": previous}
                    body = {key: record[key] for key in ("previous_hash", "event", "timestamp")}
                    expected = sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
                    if record.get("entry_hash") != expected:
                        return {"valid": False, "entries": entries, "last_hash": previous}
                    previous = expected
                    entries += 1
            except (OSError, KeyError, TypeError, AttributeError, ValueError):
                return {"valid": False, "entries": entries, "last_hash": previous}
            return {"valid": True, "entries": entries, "last_hash": previous}

    def _repair_torn_tail(self) -> bool:
        """Set aside an unterminated final record left by a crash mid-append.

        Only an unparseable fragment with no newline qualifies: it was never
        fsynced as a whole record, so no caller was told it was written. Any
        other damage is left alone and keeps the chain failing closed.
        """
        if not self.path.is_file():
            return False
        raw = self.path.read_bytes()
        if not raw or raw.endswith(b"\n"):
            return False
        cut = raw.rfind(b"\n") + 1
        try:
            json.loads(raw[cut:])
        except ValueError:
            with open(str(self.path) + ".torn", "ab") as torn:
                torn.write(raw[cut:] + b"\n")
                torn.flush()
                os.fsync(torn.fileno())
            with self.path.open("r+b") as stream:
                stream.truncate(cut)
                os.fsync(stream.fileno())
            return True
        with self.path.open("ab") as stream:
            stream.write(b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        return False

    def append(self, event: dict) -> str:
        with self._lock:
            self._repair_torn_tail()
            status = self.verify()
            if not status["valid"]:
                raise SafetyError("Audit chain integrity check failed; refusing to append.")
            body = {"previous_hash": status["last_hash"], "event": event, "timestamp": time.time()}
            digest = sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            encoded = (json.dumps({**body, "entry_hash": digest}, sort_keys=True) + "\n").encode()
            fd = os.open(self.path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
            try:
                view = memoryview(encoded)
                while view:
                    written = os.write(fd, view)
                    view = view[written:]
                os.fsync(fd)
            finally:
                os.close(fd)
            return digest

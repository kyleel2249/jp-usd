"""Vendor-separated USB flash package indexing and Alcor module resolution.

This imports metadata from operator-supplied vendor packages. It never edits, patches,
combines, or flashes firmware binaries. Alcor module resolution is restricted to the
exact Alcor controller catalogue and never falls back to another vendor.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
ALCOR_CONTROLLER_RELATIVE = Path("UfdApi") / "UfdApi_X3" / "CTL" / "28"
ALCOR_MODULE_DIRS = ("BIN", "DGD_BIN", "SCAN_BIN")


class VendorFlashError(ValueError):
    """Invalid, incomplete, or incompatible vendor flash package metadata."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_ini_pairs(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_number, raw in enumerate(path.read_text(encoding="latin-1").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith((";", "#", "[")) or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if key:
            rows.append({"line": line_number, "key": key, "value": value})
    return rows


def _safe_child(root: Path, relative: str) -> Path:
    candidate = (root / relative).resolve()
    base = root.resolve()
    if candidate != base and base not in candidate.parents:
        raise VendorFlashError(f"Vendor package path escapes its root: {relative}")
    return candidate


def inspect_alcor_package(package_root: str | os.PathLike[str]) -> dict[str, Any]:
    """Build a hash-backed metadata index for an extracted Alcor xT23/xT24 package."""
    root = Path(package_root).resolve()
    ini_path = root / "AlcorMP.ini"
    module_path = root / ALCOR_CONTROLLER_RELATIVE / "ModuleList.ini"
    flash_path = root / ALCOR_CONTROLLER_RELATIVE / "FlashList.ini"
    if not ini_path.is_file() or not module_path.is_file() or not flash_path.is_file():
        raise VendorFlashError(
            "This is not a complete Alcor xT23/xT24 package: required INI files are missing."
        )

    ini_text = ini_path.read_text(encoding="latin-1")
    version_match = re.search(r"(?m)^\s*Ver\s*=\s*(.+?)\s*$", ini_text)
    controller_match = re.search(r"(?m)^\s*CusInfo\s*=\s*(.+?)\s*$", ini_text)
    version = version_match.group(1).strip() if version_match else "unknown"
    controller_scope = controller_match.group(1).strip() if controller_match else "unknown"

    module_files: dict[str, Path] = {}
    assets: list[dict[str, Any]] = []
    for directory in ALCOR_MODULE_DIRS:
        folder = root / ALCOR_CONTROLLER_RELATIVE / directory
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir(), key=lambda item: item.name.casefold()):
            if path.is_symlink():
                raise VendorFlashError(f"Vendor package contains a symbolic link where a BIN asset was expected: {path.name}")
            if not path.is_file() or path.suffix.casefold() != ".bin":
                continue
            module_files.setdefault(path.name.casefold(), path)
            assets.append({
                "path": path.relative_to(root).as_posix(),
                "kind": directory.casefold(),
                "size_bytes": path.stat().st_size,
                "sha256": _sha256(path),
            })

    mappings = []
    for row in _parse_ini_pairs(module_path):
        target_name = row["value"].strip().strip('"')
        resolved = module_files.get(target_name.casefold())
        mappings.append({
            "source_module": row["key"],
            "target_module": target_name,
            "target_present": resolved is not None,
            "resolved_path": resolved.relative_to(root).as_posix() if resolved else None,
            "line": row["line"],
        })

    profiles = []
    for row in _parse_ini_pairs(flash_path):
        profiles.append({
            "flash_module": row["key"],
            "parameters": [part.strip() for part in row["value"].split(",")],
            "line": row["line"],
        })

    missing = sorted(
        {item["target_module"] for item in mappings if not item["target_present"]},
        key=str.casefold,
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "catalog_kind": "vendor_flash_metadata_only",
        "manufacturer": "Alcor",
        "package": "ALCOR U2 MP",
        "version": version,
        "controller_scope": controller_scope,
        "controller_family": "Alcor UfdApi_X3 CTL/28",
        "package_root": str(root),
        "flash_profiles": profiles,
        "module_mappings": mappings,
        "assets": assets,
        "unresolved_module_targets": missing,
        "binary_payloads_included": False,
        "notes": [
            "Original vendor binaries are indexed by relative path, size and SHA-256; they are not copied into this metadata catalog.",
            "Module targets are resolved only within this Alcor package and its BIN, DGD_BIN and SCAN_BIN folders.",
            "No firmware image is selected automatically and no device command is issued by this importer.",
        ],
    }



def inspect_chipsbank_package(package_root: str | os.PathLike[str]) -> dict[str, Any]:
    """Inventory a supplied ChipsBank UMPTool folder without assuming its command ABI."""
    root = Path(package_root).resolve()
    executables = [p for p in root.rglob("*") if p.is_file() and p.name.casefold() == "umptoolv6a.exe"]
    if len(executables) != 1:
        raise VendorFlashError(
            f"Expected exactly one UmpToolV6A.exe in the supplied package; found {len(executables)}."
        )
    assets = []
    for path in sorted(root.rglob("*"), key=lambda item: str(item).casefold()):
        if path.is_symlink():
            raise VendorFlashError(f"Vendor package contains a symbolic link: {path}")
        if not path.is_file() or path.suffix.casefold() not in {
            ".exe", ".dll", ".bin", ".ini", ".sys", ".dat", ".cfg", ".cbm"
        }:
            continue
        assets.append({
            "path": path.relative_to(root).as_posix(),
            "kind": path.suffix.casefold().lstrip("."),
            "size_bytes": path.stat().st_size,
            "sha256": _sha256(path),
        })
    kinds = {item["kind"] for item in assets}
    has_companions = any(item["kind"] == "dll" for item in assets)
    has_firmware = any(item["kind"] in {"bin", "cbm"} for item in assets)
    has_configuration = any(item["kind"] in {"ini", "dat", "cfg"} for item in assets)
    has_driver = any(item["kind"] == "sys" for item in assets)
    return {
        "schema_version": SCHEMA_VERSION,
        "catalog_kind": "vendor_flash_metadata_only",
        "manufacturer": "ChipsBank",
        "package": "UMPTool V6A",
        "version": "V6A (embedded product version requires PE resource verification)",
        "controller_family": "ChipsBank (exact family not established by package inventory)",
        "package_root": str(root),
        "assets": assets,
        "source_package_complete": bool(has_companions and has_firmware and has_configuration and has_driver),
        "coverage": {
            "companion_libraries_present": has_companions,
            "firmware_or_flash_database_present": has_firmware,
            "configuration_present": has_configuration,
            "kernel_driver_present": has_driver,
        },
        "notes": [
            "This inventory records supplied files and hashes only; it does not infer firmware compatibility.",
            "No ChipsBank command is invoked and no firmware is selected or programmed.",
        ],
    }

def write_catalog(catalog: dict[str, Any], destination: str | os.PathLike[str]) -> Path:
    if catalog.get("schema_version") != SCHEMA_VERSION:
        raise VendorFlashError("Unsupported vendor catalog schema version.")
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(catalog, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return target


def load_catalog(path: str | os.PathLike[str]) -> dict[str, Any]:
    try:
        catalog = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise VendorFlashError(f"Could not load vendor flash catalog: {exc}") from exc
    if not isinstance(catalog, dict) or catalog.get("schema_version") != SCHEMA_VERSION:
        raise VendorFlashError("Unsupported or malformed vendor flash catalog.")
    if catalog.get("catalog_kind") != "vendor_flash_metadata_only":
        raise VendorFlashError("Unexpected catalog kind.")
    return catalog


def resolve_alcor_module(
    catalog: dict[str, Any],
    package_root: str | os.PathLike[str],
    source_module: str,
) -> dict[str, Any]:
    """Resolve one exact Alcor module mapping and verify its indexed content hash."""
    if (
        catalog.get("manufacturer") != "Alcor"
        or catalog.get("controller_family") != "Alcor UfdApi_X3 CTL/28"
    ):
        raise VendorFlashError("Alcor resolver cannot consume another vendor's catalog.")
    matches = [
        entry for entry in catalog.get("module_mappings", [])
        if str(entry.get("source_module", "")).casefold() == source_module.casefold()
    ]
    if len(matches) != 1:
        raise VendorFlashError(f"Expected one exact Alcor module mapping; found {len(matches)}.")
    entry = matches[0]
    if not entry.get("target_present") or not entry.get("resolved_path"):
        raise VendorFlashError(f"Alcor module target is missing: {entry.get('target_module', '')}")
    root = Path(package_root).resolve()
    target = _safe_child(root, str(entry["resolved_path"]))
    if not target.is_file():
        raise VendorFlashError("Indexed Alcor module file is no longer present.")
    indexed = next(
        (asset for asset in catalog.get("assets", []) if asset.get("path") == entry["resolved_path"]),
        None,
    )
    if indexed is None:
        raise VendorFlashError("Alcor module is not represented in the package integrity manifest.")
    actual_hash = _sha256(target)
    if actual_hash != indexed.get("sha256"):
        raise VendorFlashError("Alcor module hash differs from the imported package manifest.")
    return {
        "manufacturer": "Alcor",
        "controller_family": catalog["controller_family"],
        "source_module": entry["source_module"],
        "target_module": entry["target_module"],
        "path": str(target),
        "size_bytes": target.stat().st_size,
        "sha256": actual_hash,
    }

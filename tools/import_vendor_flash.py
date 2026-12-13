#!/usr/bin/env python3
"""Index an extracted Alcor U2 MP package without copying vendor binaries."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from jpstorage.vendor_flash import inspect_alcor_package, inspect_chipsbank_package, write_catalog


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package_root", type=Path, help="Path to the extracted Alcor U2 MP folder")
    parser.add_argument("--vendor", choices=("alcor", "chipsbank"), default="alcor")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    catalog = (inspect_alcor_package(args.package_root) if args.vendor == "alcor"
               else inspect_chipsbank_package(args.package_root))
    output = args.output or Path(f"vendor/flash-catalog/{args.vendor}.json")
    write_catalog(catalog, output)
    print(json.dumps({
        "output": str(output),
        "version": catalog["version"],
        "flash_profiles": len(catalog.get("flash_profiles", [])),
        "module_mappings": len(catalog.get("module_mappings", [])),
        "binary_assets_indexed": len(catalog["assets"]),
        "unresolved_module_targets": catalog.get("unresolved_module_targets", []),
        "source_package_complete": catalog.get("source_package_complete", True),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

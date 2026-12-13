#!/usr/bin/env python3
"""Index an extracted Alcor U2 MP package without copying vendor binaries."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from jpstorage.vendor_flash import inspect_alcor_package, write_catalog


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package_root", type=Path, help="Path to the extracted Alcor U2 MP folder")
    parser.add_argument("--output", type=Path, default=Path("vendor/flash-catalog/alcor-xT23-xT24.json"))
    args = parser.parse_args()
    catalog = inspect_alcor_package(args.package_root)
    write_catalog(catalog, args.output)
    print(json.dumps({
        "output": str(args.output),
        "version": catalog["version"],
        "flash_profiles": len(catalog["flash_profiles"]),
        "module_mappings": len(catalog["module_mappings"]),
        "binary_assets_indexed": len(catalog["assets"]),
        "unresolved_module_targets": catalog["unresolved_module_targets"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# Vendor flash packages

This directory contains metadata and import guidance, not redistributed vendor firmware.

- Alcor U2 MP xT23/xT24: import an extracted package with `python tools/import_vendor_flash.py <package-root>`.
- ChipsBank UMPTool V6A: the currently supplied source was only the main EXE. Import its complete companion package when available.

Keep vendor firmware binaries, DLLs, and kernel drivers in an access-controlled vendor package store unless their redistribution terms explicitly permit committing them to this repository. The importer records SHA-256 and file sizes so staged assets can be checked for integrity.

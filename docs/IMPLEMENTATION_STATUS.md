# Implementation status — 2026-12-12

## Implemented and present in source
- Python file-level pool; SQLite WAL/FULL metadata; whole-file allocation; synchronous file replicas; SHA-256 integrity; staged writes; transaction journal/reconciliation.
- Loopback HTTP management API and read-only Windows storage inventory.
- Fail-closed device-operation planning with stable identity checks, boot/system and protected-volume exclusion, restore-tested backup attestation, confirmation challenge and tamper-evident audit.
- Exact-match firmware package manifest/hash checks and signature-verifier integration boundary. This is not a completed universal firmware flasher or complete WinTrust integration.
- File-backed userspace RAID-5 reference backend with rotating XOR parity, stripe write-ahead journal, replay and one-member rebuild tests. This is not a kernel block device or hardware RAID.
- WDK prerequisite/signature inspection scripts and production release-gate documentation.
- CI tests across Windows and Linux, Python 3.11 and 3.12.

## Not implemented / not validated
- WDK installation in a Windows build environment; no compiled .sys driver, INF, CAT, Storport miniport or KMDF virtual-disk driver.
- Native Windows SCM service with secured named-pipe/IOCTL contract and least-privilege elevation broker.
- OS-visible unified block device.
- Production block RAID/parity engine integrated with a kernel driver; the RAID-5 code is file-backed reference/test code only.
- Native desktop application.
- Driver Verifier, Static Driver Verifier, HLK or physical hardware compatibility results.
- Publisher production signing, Microsoft attestation/WHQL, signed MSI/installer, rollback and release evidence.
- Live trading integration (intentionally absent and isolated).

## Release rule
No production deployment until all missing items are built and independently validated on Windows hardware. Never present the Python service, file-backed RAID test engine, WDK scripts, or unsigned artifacts as a production storage driver or production installer.

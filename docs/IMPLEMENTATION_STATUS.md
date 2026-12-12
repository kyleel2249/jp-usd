# Implementation status — 2026-12-12

Implemented: Python file-level pool; SQLite WAL/FULL metadata; whole-file allocation; synchronous file replicas; SHA-256 integrity; staged writes; transaction journal/reconciliation; loopback HTTP API; read-only Windows inventory; fail-closed device-operation planning with stable identity checks, boot/system and protected-volume exclusion, restore-tested backup attestation, confirmation challenge and hash-chained audit; exact-match firmware manifest/package-hash/signature-callback validation; CI tests.

Not implemented: destructive raw-disk executor; firmware flashing; native Windows service/privileged IOCTL; KMDF/Storport virtual block driver, INF/SYS/CAT or unified OS-visible disk; block RAID/parity/quorum/snapshots; native desktop app; Driver Verifier, SDV, HLK or hardware validation results; publisher signing/WHQL/signed installer; live trading integration.

Release gate: no production deployment until the driver, service, recovery path, GUI, hardware matrix, signing chain and installer are built and independently validated on Windows hardware.

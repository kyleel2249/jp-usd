# Windows WDK driver workstream — not deployable yet

The repository does not contain a compiled kernel driver, INF, signed catalog, or installer. The correct next architecture is a Storport virtual miniport (or another Microsoft-supported virtual-disk architecture chosen after a prototype), implementing SCSI request lifecycle, queueing, cancellation, flush/FUA semantics, PnP/power transitions, surprise removal, alignment and capacity reporting. The user-mode control plane must not block kernel dispatch paths.

Prerequisites: supported Windows build host, matching Visual Studio and WDK, isolated kernel-debug test system, test signing on sacrificial hardware, Driver Verifier, Static Driver Verifier, Code Analysis, HLK storage tests, crash-dump review, long-duration I/O stress, surprise-removal and power-loss tests.

Production release requires a publisher signing identity and Microsoft attestation/WHQL process. This environment cannot compile against a WDK, execute Driver Verifier, validate real hardware, or create a publisher signature. No production deployment is claimed.

Firmware flashing is inherently vendor/model/revision-specific. A universal generic firmware flasher is unsafe and technically invalid. Any later raw-write extension must bind to stable device identity, exclude boot/system/trading volumes, require verified backup, explicit operation plan, and audit.

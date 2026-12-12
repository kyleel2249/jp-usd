# Driver release blockers

Current source tree has no .sys driver, INF, CAT, Storport miniport, KMDF virtual disk, or compiled Windows kernel artifact. Do not generate fake binaries or claim a driver build from Linux/hosted CI.

The implementation must choose and document one supported architecture:
1. Storport virtual miniport for a SCSI virtual target with a fully implemented SRB request path, queueing, cancellation, PnP/power, flush/FUA and error mapping; or
2. A Microsoft-supported virtual disk framework if its semantics meet the product's requirements.

A KMDF control device alone is not an OS-visible disk. A file-system minifilter or WinFsp filesystem is not a block device. Keep privileged administration in a signed user-mode service and narrow IOCTL contract; the kernel must validate every buffer and never trust UI-provided paths or lengths.

No unrestricted disk or generic firmware-flash ioctl is permitted. Elevated administrator workflows still enforce stable hardware identity, protected-volume exclusions, verified backup, explicit operation plans and tamper-evident audit.

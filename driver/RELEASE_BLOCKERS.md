# Driver release blockers

Source for a Storport virtual miniport exists in `windows/JPUSD.Storport` (architecture 1 below was
selected). It has been compiled and statically checked in CI; it has never been loaded on a Windows
kernel by this project, and its data plane is compiled out of the production flavor.

Architecture: a Storport virtual miniport exposing a SCSI virtual target with a fully implemented SRB
request path, queueing, cancellation, PnP/power, flush/FUA and error mapping. A KMDF control device
alone is not an OS-visible disk, and a file-system minifilter or WinFsp filesystem is not a block device.
Privileged administration stays in a signed user-mode service behind a narrow IOCTL contract; the kernel
validates every buffer and never trusts UI-provided paths or lengths.

Remaining blockers (all require external parties or hardware): runtime load/enumeration/I-O validation,
Driver Verifier and HLK passes, physical-hardware and power-loss evidence, a physical-member backend wired
to `windows/JPUSD.BlockRaid`, publisher/EV signing identity, and Microsoft attestation or WHQL approval.
See `docs/ATTESTATION_AND_VALIDATION.md` and `docs/PRODUCTION_RELEASE_GATES.md`.

No unrestricted disk or generic firmware-flash ioctl is permitted. Elevated administrator workflows still
enforce stable hardware identity, protected-volume exclusions, verified backup, explicit operation plans
and tamper-evident audit.

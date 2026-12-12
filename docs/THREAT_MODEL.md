# Threat model and reliability requirements

## Assets
- User data and metadata.
- Device identity and pool membership.
- Encryption keys and credentials.
- Filesystem consistency and trading application state on the same host.
- Recovery journal and audit history.

## Threats
- Wrong-disk selection or device identity changing after hot-plug.
- Partial writes, torn metadata, stale cache, power loss, surprise removal.
- Malicious or counterfeit USB firmware and fake capacity.
- Malformed partition/filesystem metadata.
- Privilege escalation through a privileged storage service or driver.
- Pool member failure, correlated failures, ransomware, operator error.
- Installer/update rollback or unsigned driver loading.

## Controls
- Least privilege: UI unprivileged; privileged broker has narrow, audited operations.
- Stable PnP identity and revalidation immediately before privileged actions.
- Read-only default; explicit operation plans and signed audit records.
- Input validation and bounds checking for every on-disk structure.
- WAL/journal with sequence numbers, checksums, barriers, flush propagation, and replay tests.
- End-to-end checksums and periodic scrub.
- Encryption at rest with OS-backed key protection; no plaintext secrets in logs.
- Secure boot compatibility and signed driver packages.
- Fuzz parsers; use Driver Verifier and HLK.
- Backups independent of the pool; test restore, not merely backup creation.

## Failure semantics
If a member is missing, do not silently remap data. Enter a clearly reported degraded state. If metadata consistency is uncertain, fail closed/read-only until journal recovery completes. No product can guarantee availability when all copies of a file are lost.

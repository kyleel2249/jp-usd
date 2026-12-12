# Storport request lifecycle foundation

Adds a bounded request-slot lifecycle primitive for the Storport miniport.

Implemented: slot reservation/publication barriers; non-zero request and adapter-generation identity; exactly one terminal claimant among completion, cancellation, timeout, reset and abort; separate completion finalization; stale request protection against slot reuse (ABA); terminal-only release and metadata clearing; Windows host-compiled state-machine regression tests.

## Integration contract

This module is not wired to HwStartIo. It does not enqueue SRBs, perform backend I/O, allocate/copy data buffers, schedule timers/DPCs, signal the service, or call StorPortNotification(RequestComplete). The caller must allocate a fixed nonpaged slot array in adapter initialization, publish SRBs before exposing descriptors, let one terminal claimant own the SRB completion path, finish completion only when ready to notify Storport, and release slots only after timer/service/DPC/cancel references are quiesced by adapter rundown. Every service response must be fenced by request ID and adapter generation.

A timeout does not mean the service has stopped referencing a descriptor. The eventual transport needs bounded buffers and cancellation acknowledgement before reuse.

## Not production-ready

This is a kernel request-lifecycle building block, not an asynchronous Storport transport or virtual disk. Physical extent discovery/reservation, persistent cross-device mapping, RAID, SCSI data path, PnP/power handling, Driver Verifier, HLK, hardware/power-loss testing, publisher signing and Microsoft certification remain separate gates. The miniport must remain fail-closed until integrated and validated.

Administrative service operations must remain scoped, authenticated, audited and protected by system-volume and data-loss safeguards.

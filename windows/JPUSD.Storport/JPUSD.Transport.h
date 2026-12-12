#pragma once
/* Bounded asynchronous service<->miniport request transport core.
 *
 * Portable policy layer over JPUSD.RequestEngine: fixed slot table, FIFO of
 * not-yet-dispatched requests, service pull/complete, cancellation, timeout
 * sweep and adapter reset by generation. It performs no I/O, allocates no
 * memory and takes no locks; the caller must serialize calls with one lock
 * (e.g. a Storport/KSPIN lock) and complete each returned SRB exactly once.
 * Exactly-once is enforced here by the slot state machine: only the caller
 * whose terminal transition succeeds receives the SRB. */
#include "JPUSD.RequestEngine.h"

#define JPUSD_TRANSPORT_MAX_SLOTS 64u

#define JPUSD_TRANSPORT_OK 0
#define JPUSD_TRANSPORT_FULL 1
#define JPUSD_TRANSPORT_INVALID 2
#define JPUSD_TRANSPORT_EMPTY 3
#define JPUSD_TRANSPORT_STALE 4
#define JPUSD_TRANSPORT_STOPPED 5

typedef struct _JPUSD_TRANSPORT_DESCRIPTOR {
    ULONGLONG RequestId;
    ULONGLONG Generation;
    ULONGLONG StartingLba;
    ULONG ByteLength;
    ULONG Operation;
} JPUSD_TRANSPORT_DESCRIPTOR;

typedef struct _JPUSD_TRANSPORT {
    JPUSD_REQUEST_SLOT Slots[JPUSD_TRANSPORT_MAX_SLOTS];
    ULONGLONG SubmitTick[JPUSD_TRANSPORT_MAX_SLOTS];
    unsigned char Dispatched[JPUSD_TRANSPORT_MAX_SLOTS];
    ULONG Fifo[JPUSD_TRANSPORT_MAX_SLOTS];
    ULONG FifoHead;
    ULONG FifoCount;
    ULONGLONG NextRequestId;
    ULONGLONG Generation;
    ULONG Running;
} JPUSD_TRANSPORT;

/* Terminal reason reported with each reclaimed SRB. */
#define JPUSD_REASON_COMPLETED 1u
#define JPUSD_REASON_CANCELLED 2u
#define JPUSD_REASON_TIMED_OUT 3u
#define JPUSD_REASON_RESET 4u
#define JPUSD_REASON_FAILED 5u /* the service reported that the backend I/O failed */

/* Called once per reclaimed request; the SRB must be completed by the callback
 * (or queued for completion). The slot is released after the callback returns. */
typedef VOID (*JPUSD_TRANSPORT_RECLAIM)(PVOID Context, PSCSI_REQUEST_BLOCK Srb,
    ULONGLONG RequestId, ULONG Reason);

VOID JpusdTransportInitialize(JPUSD_TRANSPORT *T);
ULONG JpusdTransportStart(JPUSD_TRANSPORT *T);           /* bumps generation */
ULONG JpusdTransportSubmit(JPUSD_TRANSPORT *T, ULONG Operation, ULONGLONG Lba,
    ULONG ByteLength, PSCSI_REQUEST_BLOCK Srb, ULONGLONG NowTick, ULONGLONG *RequestId);
ULONG JpusdTransportPull(JPUSD_TRANSPORT *T, JPUSD_TRANSPORT_DESCRIPTOR *Out);
ULONG JpusdTransportComplete(JPUSD_TRANSPORT *T, ULONGLONG RequestId, ULONGLONG Generation,
    JPUSD_TRANSPORT_RECLAIM Reclaim, PVOID Context);
/* As above, but a non-zero ServiceStatus reclaims with JPUSD_REASON_FAILED so the
 * miniport completes the SRB with an error instead of success. */
ULONG JpusdTransportCompleteWithStatus(JPUSD_TRANSPORT *T, ULONGLONG RequestId,
    ULONGLONG Generation, ULONG ServiceStatus, JPUSD_TRANSPORT_RECLAIM Reclaim, PVOID Context);
ULONG JpusdTransportCancelSrb(JPUSD_TRANSPORT *T, PSCSI_REQUEST_BLOCK Srb,
    JPUSD_TRANSPORT_RECLAIM Reclaim, PVOID Context);
ULONG JpusdTransportSweepTimeouts(JPUSD_TRANSPORT *T, ULONGLONG NowTick, ULONGLONG TimeoutTicks,
    JPUSD_TRANSPORT_RECLAIM Reclaim, PVOID Context);
/* Stop accepting work, and reclaim every outstanding request. A later Start bumps the generation. */
ULONG JpusdTransportReset(JPUSD_TRANSPORT *T, JPUSD_TRANSPORT_RECLAIM Reclaim, PVOID Context);
/* The SRB of a dispatched, still-owned request, or NULL. Call under the same lock. */
PSCSI_REQUEST_BLOCK JpusdTransportDispatchedSrb(JPUSD_TRANSPORT *T, ULONGLONG RequestId,
    ULONGLONG Generation, ULONG *Operation, ULONG *ByteLength);

#pragma once
/* Bounded Storport request-slot lifecycle primitives. This module arbitrates
 * request identity and terminal ownership only; caller owns SRB completion,
 * queueing, timers/DPCs, buffers, service transport and adapter rundown. */
#ifdef JPUSD_REQUEST_ENGINE_USER_TEST
#include <windows.h>
typedef PVOID PSCSI_REQUEST_BLOCK;
#define KeMemoryBarrier() MemoryBarrier()
#else
/* storport.h relies on the kernel base types and declarations. This header is
 * also compiled as a standalone translation unit by the WDK project. */
#include <ntddk.h>
#include <storport.h>
#endif
#ifndef _IRQL_requires_max_
#define _IRQL_requires_max_(Level)
#endif
#ifndef _Inout_
#define _Inout_
#endif
#ifndef _Out_
#define _Out_
#endif
#ifndef _In_opt_
#define _In_opt_
#endif
#define JPUSD_REQUEST_ENGINE_VERSION 1u
#define JPUSD_REQUEST_STATE_FREE 0
#define JPUSD_REQUEST_STATE_RESERVED 1
#define JPUSD_REQUEST_STATE_OWNED 2
#define JPUSD_REQUEST_STATE_CLAIMING 3
#define JPUSD_REQUEST_STATE_COMPLETING 4
#define JPUSD_REQUEST_STATE_COMPLETED 5
#define JPUSD_REQUEST_STATE_CANCELLED 6
#define JPUSD_REQUEST_STATE_TIMED_OUT 7
#define JPUSD_REQUEST_STATE_RESET 8
#define JPUSD_REQUEST_STATE_ABORTED 9
#define JPUSD_REQUEST_OP_READ 1u
#define JPUSD_REQUEST_OP_WRITE 2u
#define JPUSD_REQUEST_OP_FLUSH 3u

typedef struct _JPUSD_REQUEST_SLOT {
    volatile LONG State;
    ULONGLONG RequestId;
    ULONGLONG AdapterGeneration;
    ULONGLONG StartingLba;
    ULONG ByteLength;
    ULONG Operation;
    PSCSI_REQUEST_BLOCK Srb;
} JPUSD_REQUEST_SLOT, *PJPUSD_REQUEST_SLOT;

_IRQL_requires_max_(DISPATCH_LEVEL)
VOID JpusdRequestSlotInitialize(_Out_ PJPUSD_REQUEST_SLOT Slot);
_IRQL_requires_max_(DISPATCH_LEVEL)
BOOLEAN JpusdRequestTryPublish(_Inout_ PJPUSD_REQUEST_SLOT Slot, ULONGLONG RequestId,
    ULONGLONG AdapterGeneration, ULONG Operation, ULONGLONG StartingLba,
    ULONG ByteLength, _In_opt_ PSCSI_REQUEST_BLOCK Srb);
_IRQL_requires_max_(DISPATCH_LEVEL)
BOOLEAN JpusdRequestTryBeginCompletion(_Inout_ PJPUSD_REQUEST_SLOT Slot,
    ULONGLONG RequestId, ULONGLONG AdapterGeneration);
_IRQL_requires_max_(DISPATCH_LEVEL)
BOOLEAN JpusdRequestFinishCompletion(_Inout_ PJPUSD_REQUEST_SLOT Slot);
_IRQL_requires_max_(DISPATCH_LEVEL)
BOOLEAN JpusdRequestTryCancel(_Inout_ PJPUSD_REQUEST_SLOT Slot, ULONGLONG RequestId, ULONGLONG Generation);
_IRQL_requires_max_(DISPATCH_LEVEL)
BOOLEAN JpusdRequestTryTimeout(_Inout_ PJPUSD_REQUEST_SLOT Slot, ULONGLONG RequestId, ULONGLONG Generation);
_IRQL_requires_max_(DISPATCH_LEVEL)
BOOLEAN JpusdRequestTryReset(_Inout_ PJPUSD_REQUEST_SLOT Slot, ULONGLONG RequestId, ULONGLONG Generation);
_IRQL_requires_max_(DISPATCH_LEVEL)
BOOLEAN JpusdRequestTryAbort(_Inout_ PJPUSD_REQUEST_SLOT Slot, ULONGLONG RequestId, ULONGLONG Generation);
_IRQL_requires_max_(DISPATCH_LEVEL)
BOOLEAN JpusdRequestTryRelease(_Inout_ PJPUSD_REQUEST_SLOT Slot);
_IRQL_requires_max_(DISPATCH_LEVEL)
LONG JpusdRequestReadState(_In_ PJPUSD_REQUEST_SLOT Slot);

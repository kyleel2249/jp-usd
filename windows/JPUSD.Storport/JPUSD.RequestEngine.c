#include "JPUSD.RequestEngine.h"

static BOOLEAN JpusdRequestIsTerminal(LONG State)
{
    return State == JPUSD_REQUEST_STATE_COMPLETED ||
        State == JPUSD_REQUEST_STATE_CANCELLED ||
        State == JPUSD_REQUEST_STATE_TIMED_OUT ||
        State == JPUSD_REQUEST_STATE_RESET ||
        State == JPUSD_REQUEST_STATE_ABORTED;
}

VOID JpusdRequestSlotInitialize(PJPUSD_REQUEST_SLOT Slot)
{
    if (Slot == NULL) return;
    Slot->RequestId = 0;
    Slot->AdapterGeneration = 0;
    Slot->StartingLba = 0;
    Slot->ByteLength = 0;
    Slot->Operation = 0;
    Slot->Srb = NULL;
    InterlockedExchange(&Slot->State, JPUSD_REQUEST_STATE_FREE);
}

BOOLEAN JpusdRequestTryPublish(PJPUSD_REQUEST_SLOT Slot, ULONGLONG RequestId,
    ULONGLONG AdapterGeneration, ULONG Operation, ULONGLONG StartingLba,
    ULONG ByteLength, PSCSI_REQUEST_BLOCK Srb)
{
    if (Slot == NULL || RequestId == 0 || AdapterGeneration == 0 ||
        (Operation != JPUSD_REQUEST_OP_READ && Operation != JPUSD_REQUEST_OP_WRITE &&
         Operation != JPUSD_REQUEST_OP_FLUSH) ||
        (Operation != JPUSD_REQUEST_OP_FLUSH && ByteLength == 0) ||
        (Operation == JPUSD_REQUEST_OP_FLUSH && ByteLength != 0)) return FALSE;

    if (InterlockedCompareExchange(&Slot->State, JPUSD_REQUEST_STATE_RESERVED,
        JPUSD_REQUEST_STATE_FREE) != JPUSD_REQUEST_STATE_FREE) return FALSE;

    Slot->RequestId = RequestId;
    Slot->AdapterGeneration = AdapterGeneration;
    Slot->Operation = Operation;
    Slot->StartingLba = StartingLba;
    Slot->ByteLength = ByteLength;
    Slot->Srb = Srb;
    KeMemoryBarrier();
    InterlockedExchange(&Slot->State, JPUSD_REQUEST_STATE_OWNED);
    return TRUE;
}

/* Claim before checking identity to prevent stale callbacks acting on a reused
 * slot (ABA). A mismatched stale caller releases its temporary claim. */
static BOOLEAN JpusdRequestClaim(PJPUSD_REQUEST_SLOT Slot, ULONGLONG RequestId,
    ULONGLONG Generation, LONG ClaimedState)
{
    if (Slot == NULL || RequestId == 0 || Generation == 0) return FALSE;
    if (InterlockedCompareExchange(&Slot->State, JPUSD_REQUEST_STATE_CLAIMING,
        JPUSD_REQUEST_STATE_OWNED) != JPUSD_REQUEST_STATE_OWNED) return FALSE;
    KeMemoryBarrier();
    if (Slot->RequestId != RequestId || Slot->AdapterGeneration != Generation) {
        InterlockedCompareExchange(&Slot->State, JPUSD_REQUEST_STATE_OWNED,
            JPUSD_REQUEST_STATE_CLAIMING);
        return FALSE;
    }
    InterlockedExchange(&Slot->State, ClaimedState);
    return TRUE;
}

BOOLEAN JpusdRequestTryBeginCompletion(PJPUSD_REQUEST_SLOT Slot, ULONGLONG RequestId, ULONGLONG Generation)
{ return JpusdRequestClaim(Slot, RequestId, Generation, JPUSD_REQUEST_STATE_COMPLETING); }

BOOLEAN JpusdRequestFinishCompletion(PJPUSD_REQUEST_SLOT Slot)
{
    if (Slot == NULL) return FALSE;
    return InterlockedCompareExchange(&Slot->State, JPUSD_REQUEST_STATE_COMPLETED,
        JPUSD_REQUEST_STATE_COMPLETING) == JPUSD_REQUEST_STATE_COMPLETING;
}

BOOLEAN JpusdRequestTryCancel(PJPUSD_REQUEST_SLOT Slot, ULONGLONG Id, ULONGLONG Gen)
{ return JpusdRequestClaim(Slot, Id, Gen, JPUSD_REQUEST_STATE_CANCELLED); }
BOOLEAN JpusdRequestTryTimeout(PJPUSD_REQUEST_SLOT Slot, ULONGLONG Id, ULONGLONG Gen)
{ return JpusdRequestClaim(Slot, Id, Gen, JPUSD_REQUEST_STATE_TIMED_OUT); }
BOOLEAN JpusdRequestTryReset(PJPUSD_REQUEST_SLOT Slot, ULONGLONG Id, ULONGLONG Gen)
{ return JpusdRequestClaim(Slot, Id, Gen, JPUSD_REQUEST_STATE_RESET); }
BOOLEAN JpusdRequestTryAbort(PJPUSD_REQUEST_SLOT Slot, ULONGLONG Id, ULONGLONG Gen)
{ return JpusdRequestClaim(Slot, Id, Gen, JPUSD_REQUEST_STATE_ABORTED); }

BOOLEAN JpusdRequestTryRelease(PJPUSD_REQUEST_SLOT Slot)
{
    LONG state;
    if (Slot == NULL) return FALSE;
    state = InterlockedCompareExchange(&Slot->State, 0, 0);
    if (!JpusdRequestIsTerminal(state)) return FALSE;
    if (InterlockedCompareExchange(&Slot->State, JPUSD_REQUEST_STATE_RESERVED, state) != state)
        return FALSE;
    Slot->RequestId = 0; Slot->AdapterGeneration = 0; Slot->StartingLba = 0;
    Slot->ByteLength = 0; Slot->Operation = 0; Slot->Srb = NULL;
    KeMemoryBarrier();
    InterlockedExchange(&Slot->State, JPUSD_REQUEST_STATE_FREE);
    return TRUE;
}

LONG JpusdRequestReadState(PJPUSD_REQUEST_SLOT Slot)
{ return Slot == NULL ? JPUSD_REQUEST_STATE_ABORTED : InterlockedCompareExchange(&Slot->State, 0, 0); }

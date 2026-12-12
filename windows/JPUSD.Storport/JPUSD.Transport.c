#include "JPUSD.Transport.h"

static VOID Reclaim1(JPUSD_TRANSPORT *T, ULONG i, ULONG Reason, LONG Terminal,
    JPUSD_TRANSPORT_RECLAIM Reclaim, PVOID Ctx, BOOLEAN *Done)
{
    PJPUSD_REQUEST_SLOT s = &T->Slots[i];
    ULONGLONG id = s->RequestId, gen = s->AdapterGeneration;
    PSCSI_REQUEST_BLOCK srb;
    BOOLEAN ok = FALSE;
    (void)Terminal;
    switch (Reason) {
    case JPUSD_REASON_CANCELLED: ok = JpusdRequestTryCancel(s, id, gen); break;
    case JPUSD_REASON_TIMED_OUT: ok = JpusdRequestTryTimeout(s, id, gen); break;
    case JPUSD_REASON_RESET: ok = JpusdRequestTryReset(s, id, gen); break;
    default: ok = JpusdRequestTryBeginCompletion(s, id, gen); break;
    }
    *Done = ok;
    if (!ok) return;
    srb = s->Srb;
    if (Reclaim != NULL) Reclaim(Ctx, srb, id, Reason);
    if (Reason == JPUSD_REASON_COMPLETED || Reason == JPUSD_REASON_FAILED)
        (void)JpusdRequestFinishCompletion(s);
    T->Dispatched[i] = 0;
    (void)JpusdRequestTryRelease(s);
}

static VOID FifoRemove(JPUSD_TRANSPORT *T, ULONG idx)
{
    ULONG n = T->FifoCount, k, w = 0, pos;
    for (k = 0; k < n; k++) {
        pos = (T->FifoHead + k) % JPUSD_TRANSPORT_MAX_SLOTS;
        if (T->Fifo[pos] != idx) {
            T->Fifo[(T->FifoHead + w) % JPUSD_TRANSPORT_MAX_SLOTS] = T->Fifo[pos];
            w++;
        }
    }
    T->FifoCount = w;
}

VOID JpusdTransportInitialize(JPUSD_TRANSPORT *T)
{
    ULONG i;
    if (T == NULL) return;
    for (i = 0; i < JPUSD_TRANSPORT_MAX_SLOTS; i++) {
        JpusdRequestSlotInitialize(&T->Slots[i]);
        T->SubmitTick[i] = 0; T->Dispatched[i] = 0; T->Fifo[i] = 0;
    }
    T->FifoHead = 0; T->FifoCount = 0; T->NextRequestId = 1;
    T->Generation = 0; T->Running = 0;
}

ULONG JpusdTransportStart(JPUSD_TRANSPORT *T)
{
    if (T == NULL) return JPUSD_TRANSPORT_INVALID;
    T->Generation++;
    T->Running = 1;
    return JPUSD_TRANSPORT_OK;
}

ULONG JpusdTransportSubmit(JPUSD_TRANSPORT *T, ULONG Op, ULONGLONG Lba, ULONG Len,
    PSCSI_REQUEST_BLOCK Srb, ULONGLONG Now, ULONGLONG *RequestId)
{
    ULONG i;
    if (T == NULL || Srb == NULL || RequestId == NULL) return JPUSD_TRANSPORT_INVALID;
    if (!T->Running) return JPUSD_TRANSPORT_STOPPED;
    if (T->FifoCount >= JPUSD_TRANSPORT_MAX_SLOTS) return JPUSD_TRANSPORT_FULL;
    for (i = 0; i < JPUSD_TRANSPORT_MAX_SLOTS; i++) {
        if (JpusdRequestReadState(&T->Slots[i]) != JPUSD_REQUEST_STATE_FREE) continue;
        if (!JpusdRequestTryPublish(&T->Slots[i], T->NextRequestId, T->Generation,
            Op, Lba, Len, Srb)) {
            /* Invalid parameters are the only deterministic failure here. */
            if (JpusdRequestReadState(&T->Slots[i]) == JPUSD_REQUEST_STATE_FREE)
                return JPUSD_TRANSPORT_INVALID;
            continue;
        }
        *RequestId = T->NextRequestId++;
        T->SubmitTick[i] = Now; T->Dispatched[i] = 0;
        T->Fifo[(T->FifoHead + T->FifoCount) % JPUSD_TRANSPORT_MAX_SLOTS] = i;
        T->FifoCount++;
        return JPUSD_TRANSPORT_OK;
    }
    return JPUSD_TRANSPORT_FULL;
}

ULONG JpusdTransportPull(JPUSD_TRANSPORT *T, JPUSD_TRANSPORT_DESCRIPTOR *Out)
{
    ULONG i;
    PJPUSD_REQUEST_SLOT s;
    if (T == NULL || Out == NULL) return JPUSD_TRANSPORT_INVALID;
    if (!T->Running) return JPUSD_TRANSPORT_STOPPED;
    if (T->FifoCount == 0) return JPUSD_TRANSPORT_EMPTY;
    i = T->Fifo[T->FifoHead];
    T->FifoHead = (T->FifoHead + 1) % JPUSD_TRANSPORT_MAX_SLOTS;
    T->FifoCount--;
    s = &T->Slots[i];
    Out->RequestId = s->RequestId; Out->Generation = s->AdapterGeneration;
    Out->StartingLba = s->StartingLba; Out->ByteLength = s->ByteLength;
    Out->Operation = s->Operation;
    T->Dispatched[i] = 1;
    return JPUSD_TRANSPORT_OK;
}

static LONG FindById(JPUSD_TRANSPORT *T, ULONGLONG Id)
{
    ULONG i;
    for (i = 0; i < JPUSD_TRANSPORT_MAX_SLOTS; i++) {
        LONG st = JpusdRequestReadState(&T->Slots[i]);
        if (st == JPUSD_REQUEST_STATE_OWNED && T->Slots[i].RequestId == Id) return (LONG)i;
    }
    return -1;
}

ULONG JpusdTransportComplete(JPUSD_TRANSPORT *T, ULONGLONG Id, ULONGLONG Gen,
    JPUSD_TRANSPORT_RECLAIM Reclaim, PVOID Ctx)
{
    return JpusdTransportCompleteWithStatus(T, Id, Gen, 0, Reclaim, Ctx);
}

ULONG JpusdTransportCompleteWithStatus(JPUSD_TRANSPORT *T, ULONGLONG Id, ULONGLONG Gen,
    ULONG ServiceStatus, JPUSD_TRANSPORT_RECLAIM Reclaim, PVOID Ctx)
{
    LONG i; BOOLEAN done;
    if (T == NULL || Id == 0) return JPUSD_TRANSPORT_INVALID;
    i = FindById(T, Id);
    /* Unknown, already-terminal or never-dispatched ids are rejected. */
    if (i < 0 || !T->Dispatched[i] || T->Slots[i].AdapterGeneration != Gen)
        return JPUSD_TRANSPORT_STALE;
    Reclaim1(T, (ULONG)i,
        ServiceStatus == 0 ? JPUSD_REASON_COMPLETED : JPUSD_REASON_FAILED, 0, Reclaim, Ctx, &done);
    return done ? JPUSD_TRANSPORT_OK : JPUSD_TRANSPORT_STALE;
}

ULONG JpusdTransportCancelSrb(JPUSD_TRANSPORT *T, PSCSI_REQUEST_BLOCK Srb,
    JPUSD_TRANSPORT_RECLAIM Reclaim, PVOID Ctx)
{
    ULONG i, n = 0; BOOLEAN done;
    if (T == NULL || Srb == NULL) return 0;
    for (i = 0; i < JPUSD_TRANSPORT_MAX_SLOTS; i++) {
        if (JpusdRequestReadState(&T->Slots[i]) == JPUSD_REQUEST_STATE_OWNED &&
            T->Slots[i].Srb == Srb) {
            if (!T->Dispatched[i]) FifoRemove(T, i);
            Reclaim1(T, i, JPUSD_REASON_CANCELLED, 0, Reclaim, Ctx, &done);
            if (done) n++;
        }
    }
    return n;
}

ULONG JpusdTransportSweepTimeouts(JPUSD_TRANSPORT *T, ULONGLONG Now, ULONGLONG Timeout,
    JPUSD_TRANSPORT_RECLAIM Reclaim, PVOID Ctx)
{
    ULONG i, n = 0; BOOLEAN done;
    if (T == NULL || Timeout == 0) return 0;
    for (i = 0; i < JPUSD_TRANSPORT_MAX_SLOTS; i++) {
        if (JpusdRequestReadState(&T->Slots[i]) == JPUSD_REQUEST_STATE_OWNED &&
            Now - T->SubmitTick[i] >= Timeout) {
            if (!T->Dispatched[i]) FifoRemove(T, i);
            Reclaim1(T, i, JPUSD_REASON_TIMED_OUT, 0, Reclaim, Ctx, &done);
            if (done) n++;
        }
    }
    return n;
}

ULONG JpusdTransportReset(JPUSD_TRANSPORT *T, JPUSD_TRANSPORT_RECLAIM Reclaim, PVOID Ctx)
{
    ULONG i, n = 0; BOOLEAN done;
    if (T == NULL) return 0;
    T->Running = 0;
    for (i = 0; i < JPUSD_TRANSPORT_MAX_SLOTS; i++) {
        if (JpusdRequestReadState(&T->Slots[i]) == JPUSD_REQUEST_STATE_OWNED) {
            Reclaim1(T, i, JPUSD_REASON_RESET, 0, Reclaim, Ctx, &done);
            if (done) n++;
        }
    }
    T->FifoHead = 0; T->FifoCount = 0;
    return n;
}

PSCSI_REQUEST_BLOCK JpusdTransportDispatchedSrb(JPUSD_TRANSPORT *T, ULONGLONG Id,
    ULONGLONG Gen, ULONG *Operation, ULONG *ByteLength)
{
    LONG i;
    if (T == NULL || Id == 0 || Operation == NULL || ByteLength == NULL) return NULL;
    i = FindById(T, Id);
    if (i < 0 || !T->Dispatched[i] || T->Slots[i].AdapterGeneration != Gen) return NULL;
    *Operation = T->Slots[i].Operation;
    *ByteLength = T->Slots[i].ByteLength;
    return T->Slots[i].Srb;
}

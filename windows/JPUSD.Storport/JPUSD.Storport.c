#include <ntddk.h>
#include <storport.h>
#include <ntddscsi.h>
#include "JPUSD.Storport.ControlProtocol.h"
#include "JPUSD.Transport.h"
#include "JPUSD.Target.h"

C_ASSERT(sizeof(JPUSD_STORPORT_SERVICE_REQUEST) == 24);
C_ASSERT(sizeof(JPUSD_STORPORT_SERVICE_RESPONSE) == 40);
C_ASSERT(sizeof(JPUSD_XFER_HEADER) == 64);

#ifndef JPUSD_ENABLE_LAB_DATA_PLANE
#define JPUSD_ENABLE_LAB_DATA_PLANE 0
#endif

/*
 * JP-USD Storport virtual miniport.
 *
 * LAB BUILD: compiled and statically validated in CI; it has not been loaded or
 * run on a Windows kernel. Install only on a disposable test VM.
 *
 * With no service attached there is no logical unit (fail closed). After
 * ATTACH, one LUN is exposed; READ/WRITE/FLUSH SRBs wait in a bounded
 * transport until the service FETCHes and COMPLETEs them. A one-second timer
 * fails requests the service does not answer, and detaches a silent service.
 * Write data is never reported successful unless the service confirms it.
 */

#define JPUSD_REQUEST_TIMEOUT_SECONDS 15
#define JPUSD_SERVICE_IDLE_SECONDS 30

#define JPUSD_ADAPTER_STATE_DISCOVERED 1
#define JPUSD_ADAPTER_STATE_RUNNING    2
#define JPUSD_ADAPTER_STATE_STOPPED    3
#define JPUSD_ADAPTER_STATE_REMOVED    4

typedef struct _JPUSD_ADAPTER_EXTENSION {
    volatile LONG LifecycleState;
    ULONG Signature;
    JPUSD_TRANSPORT Transport;
    ULONGLONG CapacityBlocks;   /* 0 while no service is attached */
    ULONG BlockBytes;
    ULONGLONG SessionId;
    ULONGLONG NextSessionId;
    ULONGLONG TickSeconds;
    ULONGLONG LastServiceTick;
    PVOID TimerHandle;
} JPUSD_ADAPTER_EXTENSION, *PJPUSD_ADAPTER_EXTENSION;

#define JPUSD_ADAPTER_SIGNATURE 'DSUJ'

HW_INITIALIZE JpusdHwInitialize;
HW_STARTIO JpusdHwStartIo;
VIRTUAL_HW_FIND_ADAPTER JpusdVirtualFindAdapter;
HW_RESET_BUS JpusdHwResetBus;
HW_ADAPTER_CONTROL JpusdHwAdapterControl;
HW_FREE_ADAPTER_RESOURCES JpusdHwFreeAdapterResources;
HW_PROCESS_SERVICE_REQUEST JpusdHwProcessServiceRequest;
HW_COMPLETE_SERVICE_IRP JpusdHwCompleteServiceIrp;

static VOID
JpusdAcquireLock(PJPUSD_ADAPTER_EXTENSION Extension, PSTOR_LOCK_HANDLE LockHandle)
{
    StorPortAcquireSpinLock(Extension, InterruptLock, NULL, LockHandle);
}

static VOID
JpusdReleaseLock(PJPUSD_ADAPTER_EXTENSION Extension, PSTOR_LOCK_HANDLE LockHandle)
{
    StorPortReleaseSpinLock(Extension, LockHandle);
}

/* SRBs reclaimed under the lock are completed after it is released. */
typedef struct _JPUSD_DONE_LIST {
    ULONG Count;
    struct { PSCSI_REQUEST_BLOCK Srb; ULONG Reason; } Items[JPUSD_TRANSPORT_MAX_SLOTS];
} JPUSD_DONE_LIST;

static VOID
JpusdCollect(PVOID Context, PSCSI_REQUEST_BLOCK Srb, ULONGLONG RequestId, ULONG Reason)
{
    JPUSD_DONE_LIST *done = (JPUSD_DONE_LIST *)Context;
    UNREFERENCED_PARAMETER(RequestId);
    if (done->Count < JPUSD_TRANSPORT_MAX_SLOTS) {
        done->Items[done->Count].Srb = Srb;
        done->Items[done->Count].Reason = Reason;
        done->Count++;
    }
}

static VOID
JpusdSetSense(PSCSI_REQUEST_BLOCK Srb, UCHAR Key, UCHAR Asc)
{
    PUCHAR sense = (PUCHAR)Srb->SenseInfoBuffer;
    Srb->ScsiStatus = SCSISTAT_CHECK_CONDITION;
    Srb->SrbStatus = SRB_STATUS_ERROR;
    Srb->DataTransferLength = 0;
    if (sense != NULL && Srb->SenseInfoBufferLength >= 18) {
        RtlZeroMemory(sense, Srb->SenseInfoBufferLength);
        sense[0] = 0x70; sense[2] = Key; sense[7] = 10; sense[12] = Asc;
        Srb->SrbStatus |= SRB_STATUS_AUTOSENSE_VALID;
    }
}

/* Each SRB reaches this exactly once: the transport hands it out only to the
 * caller that won its terminal state transition. */
static VOID
JpusdCompleteList(PVOID Extension, JPUSD_DONE_LIST *Done)
{
    ULONG i;
    for (i = 0; i < Done->Count; i++) {
        PSCSI_REQUEST_BLOCK srb = Done->Items[i].Srb;
        switch (Done->Items[i].Reason) {
        case JPUSD_REASON_COMPLETED:
            if (srb->SrbStatus == SRB_STATUS_PENDING) {
                srb->SrbStatus = SRB_STATUS_SUCCESS;
                srb->ScsiStatus = SCSISTAT_GOOD;
            }
            break;
        case JPUSD_REASON_CANCELLED:
            srb->SrbStatus = SRB_STATUS_ABORTED; srb->DataTransferLength = 0; break;
        case JPUSD_REASON_TIMED_OUT:
            srb->SrbStatus = SRB_STATUS_TIMEOUT; srb->DataTransferLength = 0; break;
        default:
            srb->SrbStatus = SRB_STATUS_BUS_RESET; srb->DataTransferLength = 0; break;
        }
        StorPortNotification(RequestComplete, Extension, srb);
    }
}

/* Caller holds the lock. Fails every outstanding request and fences the old
 * generation; new work is accepted again immediately. */
static VOID
JpusdResetLocked(PJPUSD_ADAPTER_EXTENSION Extension, JPUSD_DONE_LIST *Done)
{
    (VOID)JpusdTransportReset(&Extension->Transport, JpusdCollect, Done);
    (VOID)JpusdTransportStart(&Extension->Transport);
}

static VOID
JpusdDetachLocked(PJPUSD_ADAPTER_EXTENSION Extension, JPUSD_DONE_LIST *Done)
{
    Extension->CapacityBlocks = 0;
    Extension->BlockBytes = 0;
    Extension->SessionId = 0;
    JpusdResetLocked(Extension, Done);
}

static VOID JpusdTimerRoutine(PVOID DeviceExtension, PVOID Context);

static VOID
JpusdScheduleTimer(PJPUSD_ADAPTER_EXTENSION Extension)
{
    STOR_LOCK_HANDLE lockHandle;
    if (Extension == NULL) return;
    JpusdAcquireLock(Extension, &lockHandle);
    if (Extension->TimerHandle != NULL &&
        InterlockedCompareExchange(&Extension->LifecycleState, 0, 0) == JPUSD_ADAPTER_STATE_RUNNING) {
        (VOID)StorPortRequestTimer(Extension, Extension->TimerHandle,
            JpusdTimerRoutine, NULL, 1000000ULL, 0);
    }
    JpusdReleaseLock(Extension, &lockHandle);
}

static VOID
JpusdCancelTimer(PJPUSD_ADAPTER_EXTENSION Extension)
{
    STOR_LOCK_HANDLE lockHandle;
    if (Extension == NULL) return;
    JpusdAcquireLock(Extension, &lockHandle);
    if (Extension->TimerHandle != NULL) {
        (VOID)StorPortRequestTimer(Extension, Extension->TimerHandle,
            JpusdTimerRoutine, NULL, 0, 0);
    }
    JpusdReleaseLock(Extension, &lockHandle);
}

_Use_decl_annotations_
static VOID
JpusdTimerRoutine(PVOID DeviceExtension, PVOID Context)
{
    PJPUSD_ADAPTER_EXTENSION extension = (PJPUSD_ADAPTER_EXTENSION)DeviceExtension;
    JPUSD_DONE_LIST done;
    BOOLEAN lost = FALSE;
    STOR_LOCK_HANDLE lockHandle;

    UNREFERENCED_PARAMETER(Context);
    if (extension == NULL || extension->Signature != JPUSD_ADAPTER_SIGNATURE) return;
    done.Count = 0;
    JpusdAcquireLock(extension, &lockHandle);
    extension->TickSeconds++;
    (VOID)JpusdTransportSweepTimeouts(&extension->Transport, extension->TickSeconds,
        JPUSD_REQUEST_TIMEOUT_SECONDS, JpusdCollect, &done);
    if (extension->SessionId != 0 &&
        extension->TickSeconds - extension->LastServiceTick >= JPUSD_SERVICE_IDLE_SECONDS) {
        JpusdDetachLocked(extension, &done);
        lost = TRUE;
    }
    JpusdReleaseLock(extension, &lockHandle);
    JpusdCompleteList(extension, &done);
    if (lost) StorPortNotification(BusChangeDetected, extension, 0);
    if (InterlockedCompareExchange(&extension->LifecycleState, 0, 0) == JPUSD_ADAPTER_STATE_RUNNING)
        JpusdScheduleTimer(extension);
}

_Use_decl_annotations_
ULONG
JpusdVirtualFindAdapter(
    PVOID DeviceExtension,
    PVOID HwContext,
    PVOID BusInformation,
    PVOID LowerDevice,
    PCHAR ArgumentString,
    PPORT_CONFIGURATION_INFORMATION ConfigInfo,
    PBOOLEAN Again
)
{
    PJPUSD_ADAPTER_EXTENSION extension = (PJPUSD_ADAPTER_EXTENSION)DeviceExtension;
    LARGE_INTEGER performanceCounter;

    UNREFERENCED_PARAMETER(HwContext);
    UNREFERENCED_PARAMETER(BusInformation);
    UNREFERENCED_PARAMETER(LowerDevice);
    UNREFERENCED_PARAMETER(ArgumentString);

    if (ConfigInfo == NULL || Again == NULL || extension == NULL) {
        return SP_RETURN_BAD_CONFIG;
    }

    *Again = FALSE;

    /*
     * Storport owns and preinitializes ConfigInfo. Do not zero it.
     * VirtualDevice is mandatory for a VMiniport.
     */
    ConfigInfo->VirtualDevice = TRUE;
    ConfigInfo->NumberOfBuses = 1;
    ConfigInfo->MaximumNumberOfTargets = 1;
    ConfigInfo->MaximumNumberOfLogicalUnits = 1;
    ConfigInfo->MaximumTransferLength = JPUSD_MAX_TRANSFER_BYTES;
    ConfigInfo->NumberOfPhysicalBreaks = 1;
    ConfigInfo->MapBuffers = STOR_MAP_ALL_BUFFERS_INCLUDING_READ_WRITE;
    ConfigInfo->TaggedQueuing = TRUE;
    ConfigInfo->AutoRequestSense = TRUE;
    ConfigInfo->MultipleRequestPerLu = TRUE;
    ConfigInfo->NeedPhysicalAddresses = FALSE;

    JpusdTransportInitialize(&extension->Transport);
    (VOID)JpusdTransportStart(&extension->Transport);
    extension->CapacityBlocks = 0;
    extension->BlockBytes = 0;
    extension->SessionId = 0;
    if (StorPortQueryPerformanceCounter(DeviceExtension, NULL, &performanceCounter) != STOR_STATUS_SUCCESS)
        return SP_RETURN_ERROR;
    extension->NextSessionId = (ULONGLONG)performanceCounter.QuadPart | 1;
    extension->TickSeconds = 0;
    extension->LastServiceTick = 0;
    extension->TimerHandle = NULL;
    if (StorPortInitializeTimer(DeviceExtension, &extension->TimerHandle) != STOR_STATUS_SUCCESS)
        return SP_RETURN_ERROR;
    extension->Signature = JPUSD_ADAPTER_SIGNATURE;
    InterlockedExchange(&extension->LifecycleState, JPUSD_ADAPTER_STATE_DISCOVERED);

    return SP_RETURN_FOUND;
}

_Use_decl_annotations_
BOOLEAN
JpusdHwInitialize(PVOID DeviceExtension)
{
    PJPUSD_ADAPTER_EXTENSION extension = (PJPUSD_ADAPTER_EXTENSION)DeviceExtension;

    if (extension == NULL || extension->Signature != JPUSD_ADAPTER_SIGNATURE) {
        return FALSE;
    }

    InterlockedExchange(&extension->LifecycleState, JPUSD_ADAPTER_STATE_RUNNING);
    if (extension->TimerHandle != NULL) {
        (VOID)StorPortRequestTimer(extension, extension->TimerHandle,
            JpusdTimerRoutine, NULL, 1000000ULL, 0);
    }
    return TRUE;
}

static VOID
JpusdExecuteScsi(PJPUSD_ADAPTER_EXTENSION Extension, PSCSI_REQUEST_BLOCK Srb)
{
    JPUSD_TARGET_RESULT result;
    PVOID data = NULL;
    ULONGLONG requestId;
    ULONG submit = JPUSD_TRANSPORT_OK;
    STOR_LOCK_HANDLE lockHandle;

    if (Srb->DataTransferLength != 0 &&
        StorPortGetSystemAddress(Extension, Srb, &data) != STOR_STATUS_SUCCESS) {
        Srb->SrbStatus = SRB_STATUS_ERROR;
        Srb->DataTransferLength = 0;
        StorPortNotification(RequestComplete, Extension, Srb);
        return;
    }

    JpusdAcquireLock(Extension, &lockHandle);
    if (Srb->PathId != 0 || Srb->TargetId != 0 || Srb->Lun != 0 || Extension->SessionId == 0) {
        JpusdReleaseLock(Extension, &lockHandle);
        Srb->SrbStatus = SRB_STATUS_NO_DEVICE;
        Srb->DataTransferLength = 0;
        StorPortNotification(RequestComplete, Extension, Srb);
        return;
    }
    JpusdTargetHandle(Srb->Cdb, Srb->CdbLength, Extension->CapacityBlocks,
        Extension->BlockBytes, (uint8_t *)data, Srb->DataTransferLength, &result);
    if (result.Action != JPUSD_TARGET_COMPLETE) {
        Srb->SrbStatus = SRB_STATUS_PENDING;
        submit = JpusdTransportSubmit(&Extension->Transport,
            result.Action == JPUSD_TARGET_READ ? JPUSD_REQUEST_OP_READ :
            result.Action == JPUSD_TARGET_WRITE ? JPUSD_REQUEST_OP_WRITE : JPUSD_REQUEST_OP_FLUSH,
            result.Lba, result.Action == JPUSD_TARGET_FLUSH ? 0 : result.TransferBytes,
            Srb, Extension->TickSeconds, &requestId);
        if (submit == JPUSD_TRANSPORT_OK) {
            if (result.Action != JPUSD_TARGET_FLUSH) Srb->DataTransferLength = result.TransferBytes;
            JpusdReleaseLock(Extension, &lockHandle);
            return; /* the transport owns the SRB now */
        }
    }
    JpusdReleaseLock(Extension, &lockHandle);

    if (result.Action != JPUSD_TARGET_COMPLETE) {
        Srb->SrbStatus = SRB_STATUS_BUSY; /* queue full: Storport retries */
        Srb->DataTransferLength = 0;
    } else if (result.ScsiStatus != JPUSD_SCSI_GOOD) {
        JpusdSetSense(Srb, result.SenseKey, result.Asc);
    } else {
        Srb->SrbStatus = SRB_STATUS_SUCCESS;
        Srb->ScsiStatus = SCSISTAT_GOOD;
        Srb->DataTransferLength = result.TransferBytes;
    }
    StorPortNotification(RequestComplete, Extension, Srb);
}

_Use_decl_annotations_
BOOLEAN
JpusdHwStartIo(PVOID DeviceExtension, PSCSI_REQUEST_BLOCK Srb)
{
    PJPUSD_ADAPTER_EXTENSION extension = (PJPUSD_ADAPTER_EXTENSION)DeviceExtension;
    JPUSD_DONE_LIST done;
    ULONG submit;
    ULONGLONG requestId;
    UCHAR status = SRB_STATUS_SUCCESS;
    STOR_LOCK_HANDLE lockHandle;

    if (Srb == NULL) {
        return FALSE;
    }
    if (extension == NULL || extension->Signature != JPUSD_ADAPTER_SIGNATURE) {
        Srb->SrbStatus = SRB_STATUS_NO_DEVICE;
        StorPortNotification(RequestComplete, DeviceExtension, Srb);
        return TRUE;
    }

    done.Count = 0;
    switch (Srb->Function) {
    case SRB_FUNCTION_EXECUTE_SCSI:
        JpusdExecuteScsi(extension, Srb);
        return TRUE;

    case SRB_FUNCTION_FLUSH:
    case SRB_FUNCTION_SHUTDOWN:
        JpusdAcquireLock(extension, &lockHandle);
        if (extension->SessionId != 0) {
            Srb->SrbStatus = SRB_STATUS_PENDING;
            submit = JpusdTransportSubmit(&extension->Transport, JPUSD_REQUEST_OP_FLUSH, 0, 0,
                Srb, extension->TickSeconds, &requestId);
            if (submit == JPUSD_TRANSPORT_OK) {
                JpusdReleaseLock(extension, &lockHandle);
                return TRUE;
            }
            status = SRB_STATUS_BUSY;
        }
        JpusdReleaseLock(extension, &lockHandle);
        break;

    case SRB_FUNCTION_ABORT_COMMAND:
        JpusdAcquireLock(extension, &lockHandle);
        if (JpusdTransportCancelSrb(&extension->Transport, Srb->NextSrb,
                JpusdCollect, &done) == 0) {
            status = SRB_STATUS_ABORT_FAILED;
        }
        JpusdReleaseLock(extension, &lockHandle);
        break;

    case SRB_FUNCTION_RESET_BUS:
    case SRB_FUNCTION_RESET_DEVICE:
    case SRB_FUNCTION_RESET_LOGICAL_UNIT:
        JpusdAcquireLock(extension, &lockHandle);
        JpusdResetLocked(extension, &done);
        JpusdReleaseLock(extension, &lockHandle);
        break;

    case SRB_FUNCTION_PNP:
    case SRB_FUNCTION_POWER:
        break;

    default:
        status = SRB_STATUS_INVALID_REQUEST;
        break;
    }

    JpusdCompleteList(extension, &done);
    Srb->SrbStatus = status;
    StorPortNotification(RequestComplete, extension, Srb);
    return TRUE;
}

_Use_decl_annotations_
BOOLEAN
JpusdHwResetBus(PVOID DeviceExtension, ULONG PathId)
{
    PJPUSD_ADAPTER_EXTENSION extension = (PJPUSD_ADAPTER_EXTENSION)DeviceExtension;
    JPUSD_DONE_LIST done;
    STOR_LOCK_HANDLE lockHandle;

    UNREFERENCED_PARAMETER(PathId);

    if (extension == NULL || extension->Signature != JPUSD_ADAPTER_SIGNATURE) {
        return FALSE;
    }

    done.Count = 0;
    JpusdAcquireLock(extension, &lockHandle);
    JpusdResetLocked(extension, &done);
    JpusdReleaseLock(extension, &lockHandle);
    JpusdCompleteList(extension, &done);
    return TRUE;
}

/* Version 2 block transport. Returns the number of response bytes. The buffer is
 * the METHOD_BUFFERED system buffer, shared by input and output. */
static ULONG
JpusdTransfer(PJPUSD_ADAPTER_EXTENSION Extension, PUCHAR Buffer, ULONG InputLength,
    ULONG OutputLength, NTSTATUS *Status)
{
    JPUSD_XFER_HEADER header;
    JPUSD_TRANSPORT_DESCRIPTOR descriptor;
    PSCSI_REQUEST_BLOCK srb;
    JPUSD_DONE_LIST done;
    PVOID data;
    ULONG operation, length, bytes = sizeof(header);
    BOOLEAN rescan = FALSE;
    STOR_LOCK_HANDLE lockHandle;

    *Status = STATUS_SUCCESS;
    if (InputLength < sizeof(header) || OutputLength < sizeof(header)) {
        *Status = STATUS_BUFFER_TOO_SMALL;
        return 0;
    }
    RtlCopyMemory(&header, Buffer, sizeof(header));
    if (header.Size != sizeof(header) || header.Reserved != 0) {
        *Status = STATUS_INVALID_PARAMETER;
        return 0;
    }
    if (header.Operation == JPUSD_XFER_FETCH &&
        OutputLength < sizeof(header) + JPUSD_MAX_TRANSFER_BYTES) {
        *Status = STATUS_BUFFER_TOO_SMALL;
        return 0;
    }

    done.Count = 0;
    header.Status = JPUSD_XFER_STATUS_OK;
    JpusdAcquireLock(Extension, &lockHandle);

    if (header.Operation == JPUSD_XFER_ATTACH) {
#if !JPUSD_ENABLE_LAB_DATA_PLANE
        /* No production backend is approved yet. Host tests and WDK compilation
         * do not authorize OS-visible LUN publication. */
        header.Status = JPUSD_XFER_STATUS_DISABLED;
#else
        if (Extension->SessionId != 0) {
            header.Status = JPUSD_XFER_STATUS_ALREADY_ATTACHED;
        } else if ((header.BlockSize != 512 && header.BlockSize != 4096) || header.Lba == 0 ||
            header.Lba > 0x7fffffffffffffffULL / header.BlockSize) {
            *Status = STATUS_INVALID_PARAMETER;
        } else {
            Extension->CapacityBlocks = header.Lba;
            Extension->BlockBytes = header.BlockSize;
            Extension->SessionId = Extension->NextSessionId++;
            Extension->LastServiceTick = Extension->TickSeconds;
            header.SessionId = Extension->SessionId;
            rescan = TRUE;
        }
#endif
    } else if (Extension->SessionId == 0 || header.SessionId != Extension->SessionId) {
        header.Status = JPUSD_XFER_STATUS_BAD_SESSION;
    } else {
        Extension->LastServiceTick = Extension->TickSeconds;
        switch (header.Operation) {
        case JPUSD_XFER_DETACH:
            JpusdDetachLocked(Extension, &done);
            rescan = TRUE;
            break;

        case JPUSD_XFER_FETCH:
            header.ByteLength = 0;
            if (JpusdTransportPull(&Extension->Transport, &descriptor) != JPUSD_TRANSPORT_OK) {
                header.Status = JPUSD_XFER_STATUS_EMPTY;
                break;
            }
            header.RequestId = descriptor.RequestId;
            header.Generation = descriptor.Generation;
            header.Lba = descriptor.StartingLba;
            header.ByteLength = descriptor.ByteLength;
            header.RequestOperation = descriptor.Operation;
            if (descriptor.Operation == JPUSD_REQUEST_OP_WRITE) {
                srb = JpusdTransportDispatchedSrb(&Extension->Transport, descriptor.RequestId,
                    descriptor.Generation, &operation, &length);
                data = NULL;
                if (srb == NULL || length > JPUSD_MAX_TRANSFER_BYTES ||
                    StorPortGetSystemAddress(Extension, srb, &data) != STOR_STATUS_SUCCESS) {
                    header.Status = JPUSD_XFER_STATUS_STALE;
                    break; /* the timeout sweep fails the request */
                }
                RtlCopyMemory(Buffer + sizeof(header), data, length);
                bytes += length;
            }
            break;

        case JPUSD_XFER_COMPLETE:
            srb = JpusdTransportDispatchedSrb(&Extension->Transport, header.RequestId,
                header.Generation, &operation, &length);
            if (srb == NULL) {
                header.Status = JPUSD_XFER_STATUS_STALE;
                break;
            }
            if (Buffer != NULL && ((JPUSD_XFER_HEADER *)Buffer)->Status != JPUSD_XFER_STATUS_OK) {
                JpusdSetSense(srb, JPUSD_SENSE_MEDIUM_ERROR,
                    operation == JPUSD_REQUEST_OP_READ ? 0x11 : 0x0C);
            } else if (operation == JPUSD_REQUEST_OP_READ) {
                data = NULL;
                /* A short or oversized reply is an error, never partial data. */
                if (header.ByteLength != length || InputLength - sizeof(header) < length ||
                    StorPortGetSystemAddress(Extension, srb, &data) != STOR_STATUS_SUCCESS) {
                    JpusdSetSense(srb, JPUSD_SENSE_MEDIUM_ERROR, 0x11);
                } else {
                    RtlCopyMemory(data, Buffer + sizeof(header), length);
                }
            }
            (VOID)JpusdTransportComplete(&Extension->Transport, header.RequestId,
                header.Generation, JpusdCollect, &done);
            break;

        default:
            *Status = STATUS_NOT_SUPPORTED;
            break;
        }
    }

    JpusdReleaseLock(Extension, &lockHandle);
    JpusdCompleteList(Extension, &done);
    if (rescan) StorPortNotification(BusChangeDetected, Extension, 0);
    if (!NT_SUCCESS(*Status)) return 0;
    RtlCopyMemory(Buffer, &header, sizeof(header));
    return bytes;
}

_Use_decl_annotations_
SCSI_ADAPTER_CONTROL_STATUS
JpusdHwAdapterControl(
    PVOID DeviceExtension,
    SCSI_ADAPTER_CONTROL_TYPE ControlType,
    PVOID Parameters
)
{
    PJPUSD_ADAPTER_EXTENSION extension = (PJPUSD_ADAPTER_EXTENSION)DeviceExtension;

    if (extension == NULL || extension->Signature != JPUSD_ADAPTER_SIGNATURE) {
        return ScsiAdapterControlUnsuccessful;
    }

    switch (ControlType) {
    case ScsiQuerySupportedControlTypes:
    {
        PSCSI_SUPPORTED_CONTROL_TYPE_LIST supported =
            (PSCSI_SUPPORTED_CONTROL_TYPE_LIST)Parameters;

        if (supported == NULL) {
            return ScsiAdapterControlUnsuccessful;
        }

        if (supported->MaxControlType > ScsiQuerySupportedControlTypes) {
            supported->SupportedTypeList[ScsiQuerySupportedControlTypes] = TRUE;
        }
        if (supported->MaxControlType > ScsiStopAdapter) {
            supported->SupportedTypeList[ScsiStopAdapter] = TRUE;
        }
        if (supported->MaxControlType > ScsiRestartAdapter) {
            supported->SupportedTypeList[ScsiRestartAdapter] = TRUE;
        }
        return ScsiAdapterControlSuccess;
    }

    case ScsiStopAdapter:
    {
        JPUSD_DONE_LIST done;
        STOR_LOCK_HANDLE lockHandle;
        InterlockedExchange(&extension->LifecycleState, JPUSD_ADAPTER_STATE_STOPPED);
        JpusdCancelTimer(extension);
        done.Count = 0;
        JpusdAcquireLock(extension, &lockHandle);
        JpusdDetachLocked(extension, &done);
        JpusdReleaseLock(extension, &lockHandle);
        JpusdCompleteList(extension, &done);
        return ScsiAdapterControlSuccess;
    }

    case ScsiRestartAdapter:
        InterlockedExchange(&extension->LifecycleState, JPUSD_ADAPTER_STATE_RUNNING);
        JpusdScheduleTimer(extension);
        return ScsiAdapterControlSuccess;

    default:
        return ScsiAdapterControlUnsuccessful;
    }
}

_Use_decl_annotations_
VOID
JpusdHwProcessServiceRequest(PVOID DeviceExtension, PVOID IrpPointer)
{
    PJPUSD_ADAPTER_EXTENSION extension = (PJPUSD_ADAPTER_EXTENSION)DeviceExtension;
    PIRP irp = (PIRP)IrpPointer;
    PIO_STACK_LOCATION stack;
    JPUSD_STORPORT_SERVICE_REQUEST request;
    JPUSD_STORPORT_SERVICE_RESPONSE response;
    PVOID systemBuffer;

    if (irp == NULL) {
        return;
    }

    if (extension == NULL || extension->Signature != JPUSD_ADAPTER_SIGNATURE) {
        irp->IoStatus.Status = STATUS_DEVICE_REMOVED;
        irp->IoStatus.Information = 0;
        StorPortCompleteServiceIrp(DeviceExtension, irp);
        return;
    }

    stack = IoGetCurrentIrpStackLocation(irp);
    if (stack == NULL ||
        stack->Parameters.DeviceIoControl.IoControlCode != IOCTL_MINIPORT_PROCESS_SERVICE_IRP) {
        irp->IoStatus.Status = STATUS_INVALID_DEVICE_REQUEST;
        irp->IoStatus.Information = 0;
        StorPortCompleteServiceIrp(DeviceExtension, irp);
        return;
    }

    systemBuffer = irp->AssociatedIrp.SystemBuffer;
    if (systemBuffer != NULL &&
        stack->Parameters.DeviceIoControl.InputBufferLength >= 2 * sizeof(ULONG) &&
        ((PULONG)systemBuffer)[1] == JPUSD_XFER_VERSION) {
        NTSTATUS status;
        ULONG bytes = JpusdTransfer(extension, (PUCHAR)systemBuffer,
            stack->Parameters.DeviceIoControl.InputBufferLength,
            stack->Parameters.DeviceIoControl.OutputBufferLength, &status);
        irp->IoStatus.Status = status;
        irp->IoStatus.Information = bytes;
        StorPortCompleteServiceIrp(DeviceExtension, irp);
        return;
    }

    if (stack->Parameters.DeviceIoControl.InputBufferLength < sizeof(request) ||
        stack->Parameters.DeviceIoControl.OutputBufferLength < sizeof(response)) {
        irp->IoStatus.Status = STATUS_BUFFER_TOO_SMALL;
        irp->IoStatus.Information = 0;
        StorPortCompleteServiceIrp(DeviceExtension, irp);
        return;
    }

    systemBuffer = irp->AssociatedIrp.SystemBuffer;
    if (systemBuffer == NULL) {
        irp->IoStatus.Status = STATUS_INVALID_PARAMETER;
        irp->IoStatus.Information = 0;
        StorPortCompleteServiceIrp(DeviceExtension, irp);
        return;
    }

    RtlCopyMemory(&request, systemBuffer, sizeof(request));
    if (request.Size != (ULONG)sizeof(request) ||
        request.Version != JPUSD_STORPORT_PROTOCOL_VERSION ||
        request.Reserved != 0 ||
        request.RequestId == 0) {
        irp->IoStatus.Status = STATUS_INVALID_PARAMETER;
        irp->IoStatus.Information = 0;
        StorPortCompleteServiceIrp(DeviceExtension, irp);
        return;
    }

    if (request.Operation != JPUSD_STORPORT_OPERATION_QUERY_STATUS) {
        irp->IoStatus.Status = STATUS_NOT_SUPPORTED;
        irp->IoStatus.Information = 0;
        StorPortCompleteServiceIrp(DeviceExtension, irp);
        return;
    }

    RtlZeroMemory(&response, sizeof(response));
    response.Size = (ULONG)sizeof(response);
    response.Version = JPUSD_STORPORT_PROTOCOL_VERSION;
    response.Status = STATUS_SUCCESS;
    response.AdapterState = (ULONG)InterlockedCompareExchange(
        &extension->LifecycleState, 0, 0);
    {
        STOR_LOCK_HANDLE lockHandle;
        JpusdAcquireLock(extension, &lockHandle);
        response.Capabilities = extension->SessionId != 0 ? 1u : 0u; /* bit 0: backend attached */
        response.Generation = extension->Transport.Generation;
        JpusdReleaseLock(extension, &lockHandle);
    }
    response.RequestId = request.RequestId;

    RtlCopyMemory(systemBuffer, &response, sizeof(response));
    irp->IoStatus.Status = STATUS_SUCCESS;
    irp->IoStatus.Information = sizeof(response);
    StorPortCompleteServiceIrp(DeviceExtension, irp);
}

_Use_decl_annotations_
VOID
JpusdHwCompleteServiceIrp(PVOID DeviceExtension)
{
    PJPUSD_ADAPTER_EXTENSION extension = (PJPUSD_ADAPTER_EXTENSION)DeviceExtension;

    /*
     * Service IRPs are always completed inside HwProcessServiceRequest (the
     * service polls), so no IRP is ever pended and there is nothing to drain.
     */
    if (extension != NULL && extension->Signature == JPUSD_ADAPTER_SIGNATURE) {
        InterlockedExchange(&extension->LifecycleState, JPUSD_ADAPTER_STATE_REMOVED);
    }
}

_Use_decl_annotations_
VOID
JpusdHwFreeAdapterResources(PVOID DeviceExtension)
{
    PJPUSD_ADAPTER_EXTENSION extension = (PJPUSD_ADAPTER_EXTENSION)DeviceExtension;

    if (extension != NULL && extension->Signature == JPUSD_ADAPTER_SIGNATURE) {
        /* Fence callbacks before cancelling the timer; scheduling is serialized
         * with the same Storport lock, so a late callback cannot re-arm it. */
        InterlockedExchange(&extension->LifecycleState, JPUSD_ADAPTER_STATE_REMOVED);
        JpusdCancelTimer(extension);
        if (extension->TimerHandle != NULL) {
            (VOID)StorPortFreeTimer(extension, extension->TimerHandle);
            extension->TimerHandle = NULL;
        }
        extension->Signature = 0;
    }
}

_Use_decl_annotations_
NTSTATUS
DriverEntry(PDRIVER_OBJECT DriverObject, PUNICODE_STRING RegistryPath)
{
    HW_INITIALIZATION_DATA initializationData;

    RtlZeroMemory(&initializationData, sizeof(initializationData));

    initializationData.HwInitializationDataSize = sizeof(initializationData);
    initializationData.AdapterInterfaceType = Internal;
    initializationData.HwInitialize = JpusdHwInitialize;
    initializationData.HwStartIo = JpusdHwStartIo;
    initializationData.HwInterrupt = NULL;
    initializationData.HwFindAdapter = (PVOID)JpusdVirtualFindAdapter;
    initializationData.HwResetBus = JpusdHwResetBus;
    initializationData.HwDmaStarted = NULL;
    initializationData.HwAdapterState = NULL;
    initializationData.DeviceExtensionSize = sizeof(JPUSD_ADAPTER_EXTENSION);
    initializationData.SpecificLuExtensionSize = 0;
    initializationData.SrbExtensionSize = 0;
    initializationData.NumberOfAccessRanges = 0;
    initializationData.MapBuffers = STOR_MAP_ALL_BUFFERS_INCLUDING_READ_WRITE;
    initializationData.NeedPhysicalAddresses = FALSE;
    initializationData.TaggedQueuing = TRUE;
    initializationData.AutoRequestSense = TRUE;
    initializationData.MultipleRequestPerLu = TRUE;
    initializationData.HwAdapterControl = JpusdHwAdapterControl;
    initializationData.HwBuildIo = NULL;
    initializationData.HwFreeAdapterResources = JpusdHwFreeAdapterResources;
    initializationData.HwProcessServiceRequest = JpusdHwProcessServiceRequest;
    initializationData.HwCompleteServiceIrp = JpusdHwCompleteServiceIrp;
    initializationData.FeatureSupport = STOR_FEATURE_VIRTUAL_MINIPORT;
    initializationData.SrbTypeFlags = SRB_TYPE_FLAG_SCSI_REQUEST_BLOCK;
    initializationData.AddressTypeFlags = ADDRESS_TYPE_FLAG_BTL8;

    return (NTSTATUS)StorPortInitialize(
        DriverObject,
        RegistryPath,
        &initializationData,
        NULL
    );
}

#include <ntddk.h>
#include <storport.h>
#include <srb.h>

/*
 * JP-USD Storport virtual miniport integration milestone.
 *
 * This is a real Storport VMiniport entry/callback registration path, but it
 * intentionally does NOT expose a logical disk yet. The block backend,
 * durable request queue, and service transport are not implemented. Until
 * those pieces exist, every SCSI request is completed as NO_DEVICE so the
 * driver cannot advertise volatile or fictitious storage capacity.
 */

#define JPUSD_ADAPTER_STATE_DISCOVERED 1
#define JPUSD_ADAPTER_STATE_RUNNING    2
#define JPUSD_ADAPTER_STATE_STOPPED    3
#define JPUSD_ADAPTER_STATE_REMOVED    4

typedef struct _JPUSD_ADAPTER_EXTENSION {
    volatile LONG LifecycleState;
    ULONG Signature;
} JPUSD_ADAPTER_EXTENSION, *PJPUSD_ADAPTER_EXTENSION;

#define JPUSD_ADAPTER_SIGNATURE 'DSUJ'

sp_DRIVER_INITIALIZE DriverEntry;
HW_INITIALIZE JpusdHwInitialize;
HW_STARTIO JpusdHwStartIo;
VIRTUAL_HW_FIND_ADAPTER JpusdVirtualFindAdapter;
HW_RESET_BUS JpusdHwResetBus;
HW_ADAPTER_CONTROL JpusdHwAdapterControl;
HW_FREE_ADAPTER_RESOURCES JpusdHwFreeAdapterResources;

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
    ConfigInfo->MaximumTransferLength = 64 * 1024;
    ConfigInfo->NumberOfPhysicalBreaks = 1;
    ConfigInfo->MapBuffers = STOR_MAP_ALL_BUFFERS_INCLUDING_READ_WRITE;
    ConfigInfo->TaggedQueuing = TRUE;
    ConfigInfo->AutoRequestSense = TRUE;
    ConfigInfo->MultipleRequestPerLu = TRUE;
    ConfigInfo->NeedPhysicalAddresses = FALSE;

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
    return TRUE;
}

_Use_decl_annotations_
BOOLEAN
JpusdHwStartIo(PVOID DeviceExtension, PSCSI_REQUEST_BLOCK Srb)
{
    PJPUSD_ADAPTER_EXTENSION extension = (PJPUSD_ADAPTER_EXTENSION)DeviceExtension;

    if (Srb == NULL) {
        return FALSE;
    }

    /*
     * Fail closed until a persistent backend is attached. Do not complete
     * READ/WRITE, INQUIRY or capacity commands with fabricated responses.
     * The callback is asynchronous from Storport's perspective: complete
     * exactly once through StorPortNotification before returning TRUE.
     */
    Srb->SrbStatus = SRB_STATUS_NO_DEVICE;
    Srb->ScsiStatus = SCSISTAT_GOOD;
    Srb->DataTransferLength = 0;

    StorPortNotification(RequestComplete, extension, Srb);
    return TRUE;
}

_Use_decl_annotations_
BOOLEAN
JpusdHwResetBus(PVOID DeviceExtension, ULONG PathId)
{
    PJPUSD_ADAPTER_EXTENSION extension = (PJPUSD_ADAPTER_EXTENSION)DeviceExtension;

    UNREFERENCED_PARAMETER(PathId);

    if (extension == NULL || extension->Signature != JPUSD_ADAPTER_SIGNATURE) {
        return FALSE;
    }

    /* No outstanding backend requests exist in this fail-closed milestone. */
    return TRUE;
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
        InterlockedExchange(&extension->LifecycleState, JPUSD_ADAPTER_STATE_STOPPED);
        return ScsiAdapterControlSuccess;

    case ScsiRestartAdapter:
        InterlockedExchange(&extension->LifecycleState, JPUSD_ADAPTER_STATE_RUNNING);
        return ScsiAdapterControlSuccess;

    default:
        return ScsiAdapterControlUnsuccessful;
    }
}

_Use_decl_annotations_
VOID
JpusdHwFreeAdapterResources(PVOID DeviceExtension)
{
    PJPUSD_ADAPTER_EXTENSION extension = (PJPUSD_ADAPTER_EXTENSION)DeviceExtension;

    if (extension != NULL && extension->Signature == JPUSD_ADAPTER_SIGNATURE) {
        InterlockedExchange(&extension->LifecycleState, JPUSD_ADAPTER_STATE_REMOVED);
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

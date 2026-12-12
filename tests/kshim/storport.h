#pragma once
#include "ntddk.h"
typedef struct _SCSI_REQUEST_BLOCK {
    UCHAR Function, SrbStatus, ScsiStatus, PathId, TargetId, Lun, CdbLength, SenseInfoBufferLength;
    ULONG DataTransferLength;
    PVOID DataBuffer, SenseInfoBuffer;
    struct _SCSI_REQUEST_BLOCK *NextSrb;
    UCHAR Cdb[16];
    int Completions;
} SCSI_REQUEST_BLOCK, *PSCSI_REQUEST_BLOCK;
#define SRB_FUNCTION_EXECUTE_SCSI 0x00
#define SRB_FUNCTION_SHUTDOWN 0x07
#define SRB_FUNCTION_FLUSH 0x08
#define SRB_FUNCTION_ABORT_COMMAND 0x10
#define SRB_FUNCTION_RESET_BUS 0x12
#define SRB_FUNCTION_RESET_DEVICE 0x13
#define SRB_FUNCTION_RESET_LOGICAL_UNIT 0x20
#define SRB_FUNCTION_PNP 0x25
#define SRB_FUNCTION_POWER 0x1F
#define SRB_STATUS_PENDING 0x00
#define SRB_STATUS_SUCCESS 0x01
#define SRB_STATUS_ABORTED 0x02
#define SRB_STATUS_ABORT_FAILED 0x03
#define SRB_STATUS_ERROR 0x04
#define SRB_STATUS_BUSY 0x05
#define SRB_STATUS_INVALID_REQUEST 0x06
#define SRB_STATUS_NO_DEVICE 0x08
#define SRB_STATUS_TIMEOUT 0x09
#define SRB_STATUS_BUS_RESET 0x0E
#define SRB_STATUS_AUTOSENSE_VALID 0x80
#define SCSISTAT_GOOD 0x00
#define SCSISTAT_CHECK_CONDITION 0x02
#define SP_RETURN_FOUND 1
#define SP_RETURN_ERROR 2
#define SP_RETURN_BAD_CONFIG 3
#define STOR_STATUS_SUCCESS 0
#define STOR_MAP_ALL_BUFFERS_INCLUDING_READ_WRITE 2
#define STOR_FEATURE_VIRTUAL_MINIPORT 1
#define SRB_TYPE_FLAG_SCSI_REQUEST_BLOCK 1
#define ADDRESS_TYPE_FLAG_BTL8 1
#define Internal 0
typedef enum { RequestComplete, BusChangeDetected } SCSI_NOTIFICATION_TYPE;
typedef enum { ScsiQuerySupportedControlTypes, ScsiStopAdapter, ScsiRestartAdapter } SCSI_ADAPTER_CONTROL_TYPE;
typedef enum { ScsiAdapterControlSuccess, ScsiAdapterControlUnsuccessful } SCSI_ADAPTER_CONTROL_STATUS;
typedef struct { ULONG MaxControlType; BOOLEAN SupportedTypeList[8]; } SCSI_SUPPORTED_CONTROL_TYPE_LIST, *PSCSI_SUPPORTED_CONTROL_TYPE_LIST;
typedef struct { BOOLEAN VirtualDevice, TaggedQueuing, AutoRequestSense, MultipleRequestPerLu, NeedPhysicalAddresses; UCHAR NumberOfBuses, MaximumNumberOfTargets, MaximumNumberOfLogicalUnits; ULONG MaximumTransferLength, NumberOfPhysicalBreaks, MapBuffers; } PORT_CONFIGURATION_INFORMATION, *PPORT_CONFIGURATION_INFORMATION;
typedef BOOLEAN HW_INITIALIZE(PVOID);
typedef BOOLEAN HW_STARTIO(PVOID, PSCSI_REQUEST_BLOCK);
typedef ULONG VIRTUAL_HW_FIND_ADAPTER(PVOID, PVOID, PVOID, PVOID, PCHAR, PPORT_CONFIGURATION_INFORMATION, PBOOLEAN);
typedef BOOLEAN HW_RESET_BUS(PVOID, ULONG);
typedef SCSI_ADAPTER_CONTROL_STATUS HW_ADAPTER_CONTROL(PVOID, SCSI_ADAPTER_CONTROL_TYPE, PVOID);
typedef VOID HW_FREE_ADAPTER_RESOURCES(PVOID);
typedef VOID HW_PROCESS_SERVICE_REQUEST(PVOID, PVOID);
typedef VOID HW_COMPLETE_SERVICE_IRP(PVOID);
typedef struct {
    ULONG HwInitializationDataSize, AdapterInterfaceType, DeviceExtensionSize, SpecificLuExtensionSize, SrbExtensionSize, NumberOfAccessRanges, MapBuffers, FeatureSupport, SrbTypeFlags, AddressTypeFlags;
    BOOLEAN NeedPhysicalAddresses, TaggedQueuing, AutoRequestSense, MultipleRequestPerLu;
    PVOID HwInitialize, HwStartIo, HwInterrupt, HwFindAdapter, HwResetBus, HwDmaStarted, HwAdapterState, HwAdapterControl, HwBuildIo, HwFreeAdapterResources, HwProcessServiceRequest, HwCompleteServiceIrp;
} HW_INITIALIZATION_DATA;
typedef enum { DpcLock, StartIoLock, InterruptLock } STOR_SPINLOCK;
typedef struct { ULONG Opaque; } STOR_LOCK_HANDLE, *PSTOR_LOCK_HANDLE;
typedef VOID (*PHW_TIMER_EX)(PVOID DeviceExtension, PVOID Context);
typedef struct {
    int Armed;
    PVOID DeviceExtension;
    PHW_TIMER_EX Callback;
    PVOID Context;
} JPUSD_TEST_TIMER;
static JPUSD_TEST_TIMER g_jpusd_test_timer;
static inline VOID StorPortAcquireSpinLock(PVOID ext, STOR_SPINLOCK lock, PVOID context, PSTOR_LOCK_HANDLE handle)
{
    (void)ext; (void)lock; (void)context; (void)handle;
    assert(g_lock_depth == 0); g_lock_depth++;
}
static inline VOID StorPortReleaseSpinLock(PVOID ext, PSTOR_LOCK_HANDLE handle)
{
    (void)ext; (void)handle;
    assert(g_lock_depth == 1); g_lock_depth--;
}
static inline ULONG StorPortQueryPerformanceCounter(PVOID ext, LARGE_INTEGER *frequency, LARGE_INTEGER *counter)
{
    (void)ext;
    if (frequency) frequency->QuadPart = 1000000;
    if (!counter) return 1;
    counter->QuadPart = 1000;
    return STOR_STATUS_SUCCESS;
}
static inline ULONG StorPortInitializeTimer(PVOID ext, PVOID *timer)
{
    memset(&g_jpusd_test_timer, 0, sizeof(g_jpusd_test_timer));
    g_jpusd_test_timer.DeviceExtension = ext; *timer = &g_jpusd_test_timer;
    return STOR_STATUS_SUCCESS;
}
static inline ULONG StorPortRequestTimer(PVOID ext, PVOID timer, PHW_TIMER_EX callback, PVOID context,
                                         ULONGLONG value, ULONGLONG delay)
{
    JPUSD_TEST_TIMER *t = (JPUSD_TEST_TIMER *)timer;
    (void)ext; (void)delay;
    if (!t) return 1;
    if (value == 0) { t->Armed = 0; return STOR_STATUS_SUCCESS; }
    t->Callback = callback; t->Context = context; t->Armed = 1;
    return STOR_STATUS_SUCCESS;
}
static inline ULONG StorPortFreeTimer(PVOID ext, PVOID timer)
{
    JPUSD_TEST_TIMER *t = (JPUSD_TEST_TIMER *)timer; (void)ext;
    if (t) { t->Armed = 0; t->Callback = NULL; t->Context = NULL; }
    return STOR_STATUS_SUCCESS;
}
static inline VOID StorPortTestFireTimer(PVOID timer)
{
    JPUSD_TEST_TIMER *t = (JPUSD_TEST_TIMER *)timer;
    if (t && t->Armed && t->Callback) { PHW_TIMER_EX cb=t->Callback; PVOID ext=t->DeviceExtension; PVOID ctx=t->Context; t->Armed=0; cb(ext,ctx); }
}
static inline int StorPortTestTimerArmed(PVOID timer)
{
    JPUSD_TEST_TIMER *t = (JPUSD_TEST_TIMER *)timer; return t ? t->Armed : 0;
}
static int g_bus_changes;
static inline void StorPortNotification(SCSI_NOTIFICATION_TYPE type, PVOID ext, ...)
{
    __builtin_va_list ap;
    (void)ext;
    assert(g_lock_depth == 0); /* never complete while holding the adapter lock */
    __builtin_va_start(ap, ext);
    if (type == RequestComplete) __builtin_va_arg(ap, PSCSI_REQUEST_BLOCK)->Completions++;
    else g_bus_changes++;
    __builtin_va_end(ap);
}
static inline ULONG StorPortGetSystemAddress(PVOID ext, PSCSI_REQUEST_BLOCK srb, PVOID *va) { (void)ext; *va = srb->DataBuffer; return srb->DataBuffer ? 0 : 1; }
static inline void StorPortCompleteServiceIrp(PVOID ext, PVOID irp) { (void)ext; (void)irp; }
static inline ULONG StorPortInitialize(PVOID a, PVOID b, HW_INITIALIZATION_DATA *c, PVOID d) { (void)a; (void)b; (void)c; (void)d; return 0; }

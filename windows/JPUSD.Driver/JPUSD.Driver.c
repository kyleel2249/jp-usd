#include <ntddk.h>
/* WDK toolchain foundation only: no device object, disk, IOCTL, or storage I/O.
 * Portable SCSI parsing is host-tested in a separate executable; it is not
 * linked into this WDM smoke-test driver. No Storport miniport exists yet.
 */
static NTSTATUS JpusdUnsupported(PDEVICE_OBJECT DeviceObject, PIRP Irp) {
    UNREFERENCED_PARAMETER(DeviceObject);
    Irp->IoStatus.Status=STATUS_INVALID_DEVICE_REQUEST;
    Irp->IoStatus.Information=0;
    IoCompleteRequest(Irp,IO_NO_INCREMENT);
    return STATUS_INVALID_DEVICE_REQUEST;
}
static NTSTATUS JpusdCreateClose(PDEVICE_OBJECT DeviceObject, PIRP Irp) {
    UNREFERENCED_PARAMETER(DeviceObject);
    Irp->IoStatus.Status=STATUS_SUCCESS;
    Irp->IoStatus.Information=0;
    IoCompleteRequest(Irp,IO_NO_INCREMENT);
    return STATUS_SUCCESS;
}
static VOID JpusdUnload(_In_ PDRIVER_OBJECT DriverObject) { UNREFERENCED_PARAMETER(DriverObject); }
_Function_class_(DRIVER_INITIALIZE)
NTSTATUS DriverEntry(_In_ PDRIVER_OBJECT DriverObject,_In_ PUNICODE_STRING RegistryPath) {
    UNREFERENCED_PARAMETER(RegistryPath);
    for(ULONG i=0;i<=IRP_MJ_MAXIMUM_FUNCTION;++i) DriverObject->MajorFunction[i]=JpusdUnsupported;
    DriverObject->MajorFunction[IRP_MJ_CREATE]=JpusdCreateClose;
    DriverObject->MajorFunction[IRP_MJ_CLOSE]=JpusdCreateClose;
    DriverObject->DriverUnload=JpusdUnload;
    return STATUS_SUCCESS;
}
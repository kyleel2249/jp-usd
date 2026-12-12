/* Verifies the default miniport build refuses service ATTACH and never
 * publishes a capacity or LUN. This compiles the real source with the default
 * JPUSD_ENABLE_LAB_DATA_PLANE=0. */
#include <stdio.h>
#include <stdlib.h>
#include "../windows/JPUSD.Storport/JPUSD.Storport.c"

static int failures;
#define CHECK(c) do { if (!(c)) { printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #c); failures++; } } while (0)

static JPUSD_ADAPTER_EXTENSION X;
static unsigned char buffer[sizeof(JPUSD_XFER_HEADER) + JPUSD_MAX_TRANSFER_BYTES];

static NTSTATUS send_attach(JPUSD_XFER_HEADER *header)
{
    IRP irp;
    memset(&irp, 0, sizeof irp);
    header->Size = sizeof *header;
    header->Version = JPUSD_XFER_VERSION;
    memcpy(buffer, header, sizeof *header);
    irp.AssociatedIrp.SystemBuffer = buffer;
    irp.Stack.Parameters.DeviceIoControl.IoControlCode = IOCTL_MINIPORT_PROCESS_SERVICE_IRP;
    irp.Stack.Parameters.DeviceIoControl.InputBufferLength = sizeof *header;
    irp.Stack.Parameters.DeviceIoControl.OutputBufferLength = sizeof buffer;
    JpusdHwProcessServiceRequest(&X, &irp);
    if (NT_SUCCESS(irp.IoStatus.Status)) memcpy(header, buffer, sizeof *header);
    return irp.IoStatus.Status;
}

int main(void)
{
    PORT_CONFIGURATION_INFORMATION config;
    BOOLEAN again;
    JPUSD_XFER_HEADER header = {0};

    memset(&X, 0, sizeof X);
    memset(&config, 0, sizeof config);
    CHECK(JpusdVirtualFindAdapter(&X, 0, 0, 0, 0, &config, &again) == SP_RETURN_FOUND);
    CHECK(JpusdHwInitialize(&X));
    header.Operation = JPUSD_XFER_ATTACH;
    header.Lba = 2048;
    header.BlockSize = 512;
    CHECK(send_attach(&header) == STATUS_SUCCESS);
    CHECK(header.Status == JPUSD_XFER_STATUS_DISABLED);
    CHECK(header.SessionId == 0);
    CHECK(X.SessionId == 0);
    CHECK(X.CapacityBlocks == 0);
    CHECK(X.BlockBytes == 0);
    CHECK(g_bus_changes == 0);

    JpusdHwFreeAdapterResources(&X);
    if (failures) { printf("%d fail-closed test failure(s)\n", failures); return 1; }
    puts("miniport fail-closed attach tests passed");
    return 0;
}

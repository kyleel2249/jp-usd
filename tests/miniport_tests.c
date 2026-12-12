/* Drives the real miniport source against tests/kshim: SRB -> transport ->
 * service IOCTL -> backend -> completion. Host test double, not a kernel. */
#include <stdio.h>
#include <stdlib.h>
#include "../windows/JPUSD.Storport/JPUSD.Storport.c"

static int failures;
#define CHECK(c) do { if (!(c)) { printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #c); failures++; } } while (0)

static JPUSD_ADAPTER_EXTENSION X;
static unsigned char disk[1 << 20];
static unsigned char ioctlBuffer[sizeof(JPUSD_XFER_HEADER) + JPUSD_MAX_TRANSFER_BYTES];
static unsigned long long session;

static void boot(void)
{
    PORT_CONFIGURATION_INFORMATION config; BOOLEAN again;
    memset(&X, 0, sizeof X); memset(&config, 0, sizeof config);
    CHECK(JpusdVirtualFindAdapter(&X, 0, 0, 0, 0, &config, &again) == SP_RETURN_FOUND);
    CHECK(JpusdHwInitialize(&X) && StorPortTestTimerArmed(X.TimerHandle));
}
static void tick(int seconds)
{
    while (seconds-- > 0) StorPortTestFireTimer(X.TimerHandle);
}
static NTSTATUS ioctl(JPUSD_XFER_HEADER *h, const void *payload, ULONG length)
{
    IRP irp; memset(&irp, 0, sizeof irp);
    h->Size = sizeof *h; h->Version = JPUSD_XFER_VERSION;
    memcpy(ioctlBuffer, h, sizeof *h);
    if (length) memcpy(ioctlBuffer + sizeof *h, payload, length);
    irp.AssociatedIrp.SystemBuffer = ioctlBuffer;
    irp.Stack.Parameters.DeviceIoControl.IoControlCode = IOCTL_MINIPORT_PROCESS_SERVICE_IRP;
    irp.Stack.Parameters.DeviceIoControl.InputBufferLength = sizeof *h + length;
    irp.Stack.Parameters.DeviceIoControl.OutputBufferLength = sizeof ioctlBuffer;
    JpusdHwProcessServiceRequest(&X, &irp);
    if (NT_SUCCESS(irp.IoStatus.Status)) memcpy(h, ioctlBuffer, sizeof *h);
    return irp.IoStatus.Status;
}
static void attach(void)
{
    JPUSD_XFER_HEADER h = { 0 };
    h.Operation = JPUSD_XFER_ATTACH; h.Lba = sizeof disk / 512; h.BlockSize = 512;
    CHECK(ioctl(&h, 0, 0) == STATUS_SUCCESS && h.Status == JPUSD_XFER_STATUS_OK);
    session = h.SessionId;
}
/* Service one request against the RAM disk. Returns 0 when the queue is empty. */
static int serve(ULONG result)
{
    JPUSD_XFER_HEADER h = { 0 };
    h.Operation = JPUSD_XFER_FETCH; h.SessionId = session;
    CHECK(ioctl(&h, 0, 0) == STATUS_SUCCESS);
    if (h.Status != JPUSD_XFER_STATUS_OK) return 0;
    if (h.RequestOperation == JPUSD_REQUEST_OP_WRITE && result == 0)
        memcpy(disk + h.Lba * 512, ioctlBuffer + sizeof h, h.ByteLength);
    h.Operation = JPUSD_XFER_COMPLETE; h.Status = result;
    if (h.RequestOperation == JPUSD_REQUEST_OP_READ && result == 0)
        CHECK(ioctl(&h, disk + h.Lba * 512, h.ByteLength) == STATUS_SUCCESS);
    else
        CHECK(ioctl(&h, 0, 0) == STATUS_SUCCESS);
    return 1;
}
static void rw(SCSI_REQUEST_BLOCK *s, int write, ULONG lba, ULONG blocks, void *data, unsigned char *sense)
{
    memset(s, 0, sizeof *s);
    s->CdbLength = 10; s->Cdb[0] = write ? 0x2A : 0x28;
    s->Cdb[2] = (UCHAR)(lba >> 24); s->Cdb[3] = (UCHAR)(lba >> 16); s->Cdb[4] = (UCHAR)(lba >> 8); s->Cdb[5] = (UCHAR)lba;
    s->Cdb[7] = (UCHAR)(blocks >> 8); s->Cdb[8] = (UCHAR)blocks;
    s->DataBuffer = data; s->DataTransferLength = blocks * 512;
    s->SenseInfoBuffer = sense; s->SenseInfoBufferLength = sense ? 18 : 0;
}

int main(void)
{
    static unsigned char out[65536], in[65536], sense[18];
    SCSI_REQUEST_BLOCK s, t, abortSrb;
    JPUSD_XFER_HEADER h = { 0 };
    unsigned long long oldRequest, oldGeneration;
    int i;

    boot();
    rw(&s, 0, 0, 1, in, sense);
    JpusdHwStartIo(&X, &s);
    CHECK(s.SrbStatus == SRB_STATUS_NO_DEVICE && s.Completions == 1); /* fail closed */

    attach();
    CHECK(g_bus_changes == 1);
    h.Operation = JPUSD_XFER_ATTACH; h.Lba = 8; h.BlockSize = 512;
    CHECK(ioctl(&h, 0, 0) == STATUS_SUCCESS && h.Status == JPUSD_XFER_STATUS_ALREADY_ATTACHED);

    memset(&s, 0, sizeof s); s.CdbLength = 10; s.Cdb[0] = 0x25; s.DataBuffer = in; s.DataTransferLength = 8;
    JpusdHwStartIo(&X, &s);
    CHECK(s.SrbStatus == SRB_STATUS_SUCCESS && in[2] == 0x07 && in[3] == 0xFF && in[6] == 2);
    memset(&s, 0, sizeof s); s.CdbLength = 6; s.Cdb[0] = 0x12; s.Cdb[4] = 36; s.DataBuffer = in; s.DataTransferLength = 36;
    JpusdHwStartIo(&X, &s);
    CHECK(s.SrbStatus == SRB_STATUS_SUCCESS && s.DataTransferLength == 36 && memcmp(in + 8, "JPUSD", 5) == 0);

    for (i = 0; i < 65536; i++) out[i] = (unsigned char)(i * 7 + 1);
    rw(&s, 1, 8, 128, out, sense); s.Cdb[1] = 0x08; /* FUA */
    JpusdHwStartIo(&X, &s);
    CHECK(s.Completions == 0 && s.SrbStatus == SRB_STATUS_PENDING);
    CHECK(serve(0) == 1 && s.Completions == 1 && s.SrbStatus == SRB_STATUS_SUCCESS);
    memset(in, 0, sizeof in);
    rw(&s, 0, 8, 128, in, sense);
    JpusdHwStartIo(&X, &s);
    CHECK(serve(0) == 1 && s.Completions == 1 && memcmp(in, out, sizeof in) == 0);

    memset(&s, 0, sizeof s); s.Function = SRB_FUNCTION_FLUSH;
    JpusdHwStartIo(&X, &s);
    CHECK(s.Completions == 0 && serve(0) == 1 && s.Completions == 1 && s.SrbStatus == SRB_STATUS_SUCCESS);

    rw(&s, 1, 0, 1, out, sense);
    JpusdHwStartIo(&X, &s);
    CHECK(serve(JPUSD_XFER_STATUS_IO_ERROR) == 1);
    CHECK(s.Completions == 1 && (s.SrbStatus & 0x3F) == SRB_STATUS_ERROR && sense[2] == JPUSD_SENSE_MEDIUM_ERROR);

    rw(&s, 0, (ULONG)(sizeof disk / 512), 1, in, sense);
    JpusdHwStartIo(&X, &s);
    CHECK(s.Completions == 1 && sense[2] == JPUSD_SENSE_ILLEGAL_REQUEST && sense[12] == 0x21);

    /* short read reply must not be reported as success */
    rw(&s, 0, 0, 2, in, sense);
    JpusdHwStartIo(&X, &s);
    memset(&h, 0, sizeof h); h.Operation = JPUSD_XFER_FETCH; h.SessionId = session;
    ioctl(&h, 0, 0);
    h.Operation = JPUSD_XFER_COMPLETE; h.ByteLength = 512;
    ioctl(&h, disk, 512);
    CHECK(s.Completions == 1 && (s.SrbStatus & 0x3F) == SRB_STATUS_ERROR);

    /* abort, then the late reply is rejected */
    rw(&s, 1, 1, 1, out, sense);
    JpusdHwStartIo(&X, &s);
    memset(&h, 0, sizeof h); h.Operation = JPUSD_XFER_FETCH; h.SessionId = session;
    ioctl(&h, 0, 0);
    oldRequest = h.RequestId; oldGeneration = h.Generation;
    memset(&abortSrb, 0, sizeof abortSrb); abortSrb.Function = SRB_FUNCTION_ABORT_COMMAND; abortSrb.NextSrb = &s;
    JpusdHwStartIo(&X, &abortSrb);
    CHECK(s.Completions == 1 && s.SrbStatus == SRB_STATUS_ABORTED && abortSrb.SrbStatus == SRB_STATUS_SUCCESS);
    memset(&h, 0, sizeof h); h.Operation = JPUSD_XFER_COMPLETE; h.SessionId = session; h.RequestId = oldRequest; h.Generation = oldGeneration;
    ioctl(&h, 0, 0);
    CHECK(h.Status == JPUSD_XFER_STATUS_STALE && s.Completions == 1);

    /* reset completes outstanding work exactly once */
    rw(&s, 1, 2, 1, out, sense); rw(&t, 0, 3, 1, in, sense);
    JpusdHwStartIo(&X, &s); JpusdHwStartIo(&X, &t);
    CHECK(JpusdHwResetBus(&X, 0));
    CHECK(s.Completions == 1 && t.Completions == 1 && t.SrbStatus == SRB_STATUS_BUS_RESET);
    CHECK(serve(0) == 0);

    /* queue saturation returns BUSY */
    {
        static SCSI_REQUEST_BLOCK many[JPUSD_TRANSPORT_MAX_SLOTS + 1];
        for (i = 0; i <= (int)JPUSD_TRANSPORT_MAX_SLOTS; i++) { rw(&many[i], 0, 0, 1, in, sense); JpusdHwStartIo(&X, &many[i]); }
        CHECK(many[JPUSD_TRANSPORT_MAX_SLOTS].SrbStatus == SRB_STATUS_BUSY);
        tick(JPUSD_REQUEST_TIMEOUT_SECONDS);
        for (i = 0; i < (int)JPUSD_TRANSPORT_MAX_SLOTS; i++) CHECK(many[i].Completions == 1 && many[i].SrbStatus == SRB_STATUS_TIMEOUT);
    }

    /* a silent service is detached and its old session is refused */
    tick(JPUSD_SERVICE_IDLE_SECONDS);
    CHECK(X.SessionId == 0 && g_bus_changes == 2);
    memset(&h, 0, sizeof h); h.Operation = JPUSD_XFER_FETCH; h.SessionId = session;
    ioctl(&h, 0, 0);
    CHECK(h.Status == JPUSD_XFER_STATUS_BAD_SESSION);
    attach();
    JpusdHwAdapterControl(&X, ScsiStopAdapter, 0);
    CHECK(!StorPortTestTimerArmed(X.TimerHandle) && X.SessionId == 0);
    JpusdHwAdapterControl(&X, ScsiRestartAdapter, 0);
    CHECK(StorPortTestTimerArmed(X.TimerHandle));
    JpusdHwAdapterControl(&X, ScsiStopAdapter, 0);
    CHECK(!StorPortTestTimerArmed(X.TimerHandle));
    JpusdHwFreeAdapterResources(&X);

    if (failures) { printf("%d failure(s)\n", failures); return 1; }
    printf("miniport host tests passed\n");
    return 0;
}

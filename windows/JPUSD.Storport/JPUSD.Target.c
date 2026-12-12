#include "JPUSD.Target.h"

static void Zero(uint8_t* p, uint32_t n) { while (n-- != 0) *p++ = 0; }
static void Copy(uint8_t* d, const void* s, uint32_t n) {
    const uint8_t* p = (const uint8_t*)s;
    while (n-- != 0) *d++ = *p++;
}
static void Be32(uint8_t* p, uint32_t v) {
    p[0] = (uint8_t)(v >> 24); p[1] = (uint8_t)(v >> 16); p[2] = (uint8_t)(v >> 8); p[3] = (uint8_t)v;
}
static void Be64(uint8_t* p, uint64_t v) { Be32(p, (uint32_t)(v >> 32)); Be32(p + 4, (uint32_t)v); }

static void Fail(JPUSD_TARGET_RESULT* r, uint8_t key, uint8_t asc) {
    r->Action = JPUSD_TARGET_COMPLETE;
    r->ScsiStatus = JPUSD_SCSI_CHECK_CONDITION;
    r->SenseKey = key;
    r->Asc = asc;
    r->TransferBytes = 0;
}

static void Reply(JPUSD_TARGET_RESULT* r, const uint8_t* source, uint32_t length,
    uint32_t allocation, uint8_t* data, uint32_t dataLength) {
    uint32_t n = length;
    if (n > allocation) n = allocation;
    if (n > dataLength) n = dataLength;
    if (n != 0 && data == NULL) { Fail(r, JPUSD_SENSE_ILLEGAL_REQUEST, 0x24); return; }
    Copy(data, source, n);
    r->TransferBytes = n;
}

static void Inquiry(const uint8_t* cdb, JPUSD_TARGET_RESULT* r, uint8_t* data, uint32_t dataLength) {
    uint8_t b[64];
    uint32_t allocation = ((uint32_t)cdb[3] << 8) | cdb[4];
    Zero(b, sizeof(b));
    if ((cdb[1] & 1) == 0) {
        if (cdb[2] != 0) { Fail(r, JPUSD_SENSE_ILLEGAL_REQUEST, 0x24); return; }
        b[2] = 0x06; b[3] = 0x02; b[4] = 31; b[7] = 0x02; /* SPC-4, tagged queuing */
        Copy(b + 8, "JPUSD   ", 8);
        Copy(b + 16, "Pool Disk       ", 16);
        Copy(b + 32, "0001", 4);
        Reply(r, b, 36, allocation, data, dataLength);
        return;
    }
    b[1] = cdb[2];
    switch (cdb[2]) {
    case 0x00: b[3] = 3; b[4] = 0x00; b[5] = 0x80; b[6] = 0x83; Reply(r, b, 7, allocation, data, dataLength); return;
    case 0x80: b[3] = 8; Copy(b + 4, "JPUSD001", 8); Reply(r, b, 12, allocation, data, dataLength); return;
    case 0x83: /* one T10 vendor-ID designator */
        b[3] = 20; b[4] = 0x02; b[5] = 0x01; b[7] = 16;
        Copy(b + 8, "JPUSD   POOL0001", 16);
        Reply(r, b, 24, allocation, data, dataLength); return;
    default: Fail(r, JPUSD_SENSE_ILLEGAL_REQUEST, 0x24); return;
    }
}

void JpusdTargetHandle(const uint8_t* Cdb, size_t CdbLength, uint64_t CapacityBlocks,
    uint32_t BlockBytes, uint8_t* Data, uint32_t DataLength, JPUSD_TARGET_RESULT* Result) {
    uint8_t cdb[16];
    uint8_t b[32];
    JPUSD_SCSI_REQUEST request;
    JPUSD_SCSI_PARSE_STATUS status;

    if (Result == NULL) return;
    Result->Action = JPUSD_TARGET_COMPLETE;
    Result->ScsiStatus = JPUSD_SCSI_GOOD;
    Result->SenseKey = 0; Result->Asc = 0; Result->TransferBytes = 0; Result->Lba = 0;
    if (Cdb == NULL || CdbLength < 6 || CdbLength > 16) { Fail(Result, JPUSD_SENSE_ILLEGAL_REQUEST, 0x20); return; }
    Zero(cdb, sizeof(cdb));
    Copy(cdb, Cdb, (uint32_t)CdbLength);
    Zero(b, sizeof(b));

    if (cdb[0] == 0x12) { Inquiry(cdb, Result, Data, DataLength); return; }
    if (cdb[0] == 0xA0) { /* REPORT LUNS: LUN 0 only */
        b[3] = 8;
        Reply(Result, b, 16, ((uint32_t)cdb[6] << 24) | ((uint32_t)cdb[7] << 16) |
            ((uint32_t)cdb[8] << 8) | cdb[9], Data, DataLength);
        return;
    }
    if (CapacityBlocks == 0 || BlockBytes == 0) { Fail(Result, JPUSD_SENSE_NOT_READY, 0x3A); return; }

    switch (cdb[0]) {
    case 0x1A: /* MODE SENSE(6): no write cache (WCE=0), DPOFUA supported */
        b[0] = 3; b[2] = 0x10;
        Reply(Result, b, 4, cdb[4], Data, DataLength);
        return;
    case 0x5A:
        b[1] = 6; b[3] = 0x10;
        Reply(Result, b, 8, ((uint32_t)cdb[7] << 8) | cdb[8], Data, DataLength);
        return;
    case 0x1B: /* START STOP UNIT */
    case 0x1E: /* PREVENT ALLOW MEDIUM REMOVAL */
        return;
    default:
        break;
    }

    /* Every write is durable before it completes, so DPO/FUA need no extra work. */
    if (cdb[0] == 0x28 || cdb[0] == 0x2A || cdb[0] == 0x88 || cdb[0] == 0x8A)
        cdb[1] &= (uint8_t)~0x18;

    status = JpusdScsiParseCdb(cdb, CdbLength, CapacityBlocks, BlockBytes, JPUSD_MAX_TRANSFER_BYTES, &request);
    if (status != JpusdScsiParseOk) {
        Fail(Result, JPUSD_SENSE_ILLEGAL_REQUEST,
            status == JpusdScsiParseOutOfRange ? 0x21 : status == JpusdScsiParseUnsupported ? 0x20 : 0x24);
        return;
    }
    switch (request.Operation) {
    case JpusdScsiTestUnitReady:
        return;
    case JpusdScsiReadCapacity10:
        Be32(b, CapacityBlocks - 1 > UINT32_MAX ? UINT32_MAX : (uint32_t)(CapacityBlocks - 1));
        Be32(b + 4, BlockBytes);
        Reply(Result, b, 8, 8, Data, DataLength);
        return;
    case JpusdScsiReadCapacity16:
        Be64(b, CapacityBlocks - 1);
        Be32(b + 8, BlockBytes);
        Reply(Result, b, 32, ((uint32_t)cdb[11] << 16) | ((uint32_t)cdb[12] << 8) | cdb[13], Data, DataLength);
        return;
    case JpusdScsiRead:
    case JpusdScsiWrite:
        if (request.TransferBytes == 0) return;
        if (Data == NULL || DataLength < request.TransferBytes) { Fail(Result, JPUSD_SENSE_ILLEGAL_REQUEST, 0x24); return; }
        Result->Action = request.Operation == JpusdScsiRead ? JPUSD_TARGET_READ : JPUSD_TARGET_WRITE;
        Result->Lba = request.StartingLba;
        Result->TransferBytes = request.TransferBytes;
        return;
    case JpusdScsiSynchronizeCache:
        Result->Action = JPUSD_TARGET_FLUSH;
        return;
    default:
        Fail(Result, JPUSD_SENSE_ILLEGAL_REQUEST, 0x20);
        return;
    }
}

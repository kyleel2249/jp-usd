#include "JPUSD.ScsiProtocol.h"
#ifndef JPUSD_KERNEL
#include <limits.h>
#endif

static uint16_t ReadBe16(const uint8_t* p) {
    return (uint16_t)(((uint16_t)p[0] << 8) | (uint16_t)p[1]);
}
static uint32_t ReadBe32(const uint8_t* p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}
static uint64_t ReadBe64(const uint8_t* p) {
    return ((uint64_t)ReadBe32(p) << 32) | (uint64_t)ReadBe32(p + 4);
}
static JPUSD_SCSI_PARSE_STATUS SetNoData(
    JPUSD_SCSI_REQUEST* r, JPUSD_SCSI_OPERATION op) {
    r->Operation = op;
    r->StartingLba = 0;
    r->BlockCount = 0;
    r->TransferBytes = 0;
    return JpusdScsiParseOk;
}
static JPUSD_SCSI_PARSE_STATUS SetRange(
    JPUSD_SCSI_REQUEST* r, JPUSD_SCSI_OPERATION op,
    uint64_t lba, uint32_t blocks, uint64_t capacity,
    uint32_t blockBytes, uint32_t maxBytes) {
    uint64_t bytes;
    if (blocks != 0 && lba >= capacity) return JpusdScsiParseOutOfRange;
    if (blocks == 0 && lba > capacity) return JpusdScsiParseOutOfRange;
    if ((uint64_t)blocks > capacity - lba) return JpusdScsiParseOutOfRange;
    if (blockBytes == 0 || (uint64_t)blocks > UINT64_MAX / blockBytes)
        return JpusdScsiParseInvalidField;
    bytes = (uint64_t)blocks * blockBytes;
    if (bytes > maxBytes || bytes > UINT32_MAX)
        return JpusdScsiParseTransferTooLarge;
    r->Operation = op;
    r->StartingLba = lba;
    r->BlockCount = blocks;
    r->TransferBytes = (uint32_t)bytes;
    return JpusdScsiParseOk;
}

JPUSD_SCSI_PARSE_STATUS JpusdScsiParseCdb(
    const uint8_t* cdb, size_t length, uint64_t capacity,
    uint32_t blockBytes, uint32_t maxBytes, JPUSD_SCSI_REQUEST* request) {
    if (request == NULL) return JpusdScsiParseInvalidField;
    request->Operation = JpusdScsiInvalid;
    request->StartingLba = 0;
    request->BlockCount = 0;
    request->TransferBytes = 0;
    if (cdb == NULL || length == 0) return JpusdScsiParseBadLength;

    switch (cdb[0]) {
    case 0x00: /* TEST UNIT READY */
        if (length != 6) return JpusdScsiParseBadLength;
        if (cdb[1] != 0 || cdb[2] != 0 || cdb[3] != 0 ||
            cdb[4] != 0 || cdb[5] != 0)
            return JpusdScsiParseInvalidField;
        return SetNoData(request, JpusdScsiTestUnitReady);

    case 0x12: /* INQUIRY: standard inquiry only; no EVPD or CmdDt */
        if (length != 6) return JpusdScsiParseBadLength;
        if (cdb[1] != 0 || cdb[2] != 0 || cdb[3] != 0 || cdb[5] != 0)
            return JpusdScsiParseInvalidField;
        return SetNoData(request, JpusdScsiInquiry);

    case 0x25: /* READ CAPACITY(10), only PMI=0 and LBA=0 */
        if (length != 10) return JpusdScsiParseBadLength;
        for (size_t i = 1; i <= 8; ++i)
            if (cdb[i] != 0) return JpusdScsiParseInvalidField;
        return SetNoData(request, JpusdScsiReadCapacity10);

    case 0x9E: /* SERVICE ACTION IN(16), READ CAPACITY(16) */
        if (length != 16) return JpusdScsiParseBadLength;
        if (cdb[1] != 0x10 || cdb[10] != 0 || cdb[14] != 0 || cdb[15] != 0)
            return JpusdScsiParseInvalidField;
        for (size_t i = 2; i <= 9; ++i)
            if (cdb[i] != 0) return JpusdScsiParseInvalidField;
        return SetNoData(request, JpusdScsiReadCapacity16);

    case 0x28: /* READ(10) */
    case 0x2A: /* WRITE(10) */ {
        uint64_t lba;
        uint32_t blocks;
        if (length != 10) return JpusdScsiParseBadLength;
        /* FUA/DPO and group-number variants are deliberately not advertised. */
        if (cdb[1] != 0 || cdb[6] != 0 || cdb[9] != 0)
            return JpusdScsiParseInvalidField;
        lba = ReadBe32(cdb + 2);
        blocks = ReadBe16(cdb + 7);
        return SetRange(request, cdb[0] == 0x28 ? JpusdScsiRead : JpusdScsiWrite,
                        lba, blocks, capacity, blockBytes, maxBytes);
    }

    case 0x88: /* READ(16) */
    case 0x8A: /* WRITE(16) */ {
        uint64_t lba;
        uint32_t blocks;
        if (length != 16) return JpusdScsiParseBadLength;
        if (cdb[1] != 0 || cdb[14] != 0 || cdb[15] != 0)
            return JpusdScsiParseInvalidField;
        lba = ReadBe64(cdb + 2);
        blocks = ReadBe32(cdb + 10);
        return SetRange(request, cdb[0] == 0x88 ? JpusdScsiRead : JpusdScsiWrite,
                        lba, blocks, capacity, blockBytes, maxBytes);
    }

    case 0x35: /* SYNCHRONIZE CACHE(10), whole-cache flush only */
    case 0x91: /* SYNCHRONIZE CACHE(16), whole-cache flush only */
        if ((cdb[0] == 0x35 && length != 10) ||
            (cdb[0] == 0x91 && length != 16))
            return JpusdScsiParseBadLength;
        if (cdb[1] != 0) return JpusdScsiParseInvalidField;
        if (cdb[0] == 0x35) {
            for (size_t i = 2; i <= 8; ++i)
                if (cdb[i] != 0) return JpusdScsiParseInvalidField;
        } else {
            for (size_t i = 2; i <= 13; ++i)
                if (cdb[i] != 0) return JpusdScsiParseInvalidField;
        }
        return SetNoData(request, JpusdScsiSynchronizeCache);

    default:
        return JpusdScsiParseUnsupported;
    }
}

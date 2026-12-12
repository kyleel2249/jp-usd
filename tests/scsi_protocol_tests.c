#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include "JPUSD.ScsiProtocol.h"

static void PutBe32(uint8_t* p, uint32_t v) {
    p[0] = (uint8_t)(v >> 24);
    p[1] = (uint8_t)(v >> 16);
    p[2] = (uint8_t)(v >> 8);
    p[3] = (uint8_t)v;
}
static void PutBe16(uint8_t* p, uint16_t v) {
    p[0] = (uint8_t)(v >> 8);
    p[1] = (uint8_t)v;
}


static uint32_t NextRandom(uint32_t* state) {
    *state = (*state * 1664525u) + 1013904223u;
    return *state;
}

static void FuzzParserDeterministically(void) {
    uint32_t seed = 0x4A505553u;
    uint8_t cdb[32];
    for (uint32_t iteration = 0; iteration < 250000u; ++iteration) {
        size_t length = (size_t)(NextRandom(&seed) % (uint32_t)sizeof(cdb));
        uint64_t capacity = (uint64_t)(NextRandom(&seed) % 100000u) + 1u;
        uint32_t blockBytes = NextRandom(&seed) % 65537u;
        uint32_t maxBytes = NextRandom(&seed) % (4u * 1024u * 1024u);
        JPUSD_SCSI_REQUEST request;
        for (size_t i = 0; i < sizeof(cdb); ++i)
            cdb[i] = (uint8_t)NextRandom(&seed);
        JPUSD_SCSI_PARSE_STATUS status = JpusdScsiParseCdb(
            cdb, length, capacity, blockBytes, maxBytes, &request);
        assert(status >= JpusdScsiParseOk && status <= JpusdScsiParseTransferTooLarge);
        if (status == JpusdScsiParseOk) {
            assert(request.Operation != JpusdScsiInvalid);
            assert(request.TransferBytes <= maxBytes);
            if (request.Operation == JpusdScsiRead || request.Operation == JpusdScsiWrite) {
                assert(request.StartingLba <= capacity);
                assert((uint64_t)request.BlockCount <= capacity - request.StartingLba);
                assert(blockBytes != 0 || request.BlockCount == 0);
            } else {
                assert(request.StartingLba == 0);
                assert(request.BlockCount == 0);
                assert(request.TransferBytes == 0);
            }
        } else {
            assert(request.Operation == JpusdScsiInvalid);
            assert(request.StartingLba == 0);
            assert(request.BlockCount == 0);
            assert(request.TransferBytes == 0);
        }
    }
}

int main(void) {
    JPUSD_SCSI_REQUEST r;
    uint8_t read10[10] = {0x28};
    PutBe32(read10 + 2, 100);
    PutBe16(read10 + 7, 8);
    assert(JpusdScsiParseCdb(read10, sizeof(read10), 1000, 512, 1024 * 1024, &r) == JpusdScsiParseOk);
    assert(r.Operation == JpusdScsiRead && r.StartingLba == 100 && r.BlockCount == 8 && r.TransferBytes == 4096);

    uint8_t write16[16] = {0x8A};
    write16[9] = 1;
    PutBe32(write16 + 10, 2);
    assert(JpusdScsiParseCdb(write16, sizeof(write16), 1000, 4096, 1024 * 1024, &r) == JpusdScsiParseOk);
    assert(r.Operation == JpusdScsiWrite && r.StartingLba == 1 && r.BlockCount == 2 && r.TransferBytes == 8192);

    PutBe32(read10 + 2, 999);
    PutBe16(read10 + 7, 2);
    assert(JpusdScsiParseCdb(read10, sizeof(read10), 1000, 512, 1024 * 1024, &r) == JpusdScsiParseOutOfRange);

    PutBe32(read10 + 2, 0);
    PutBe16(read10 + 7, 4);
    assert(JpusdScsiParseCdb(read10, sizeof(read10), 1000, 512, 1024, &r) == JpusdScsiParseTransferTooLarge);

    assert(JpusdScsiParseCdb(read10, 9, 1000, 512, 1024 * 1024, &r) == JpusdScsiParseBadLength);
    read10[1] = 0x08; /* FUA/DPO flags are not enabled. */
    assert(JpusdScsiParseCdb(read10, sizeof(read10), 1000, 512, 1024 * 1024, &r) == JpusdScsiParseInvalidField);

    uint8_t unknown[6] = {0xFF};
    assert(JpusdScsiParseCdb(unknown, sizeof(unknown), 1000, 512, 1024 * 1024, &r) == JpusdScsiParseUnsupported);

    uint8_t tur[6] = {0x00};
    assert(JpusdScsiParseCdb(tur, sizeof(tur), 1000, 512, 1024 * 1024, &r) == JpusdScsiParseOk);
    assert(r.Operation == JpusdScsiTestUnitReady && r.TransferBytes == 0);

    uint8_t flush10[10] = {0x35};
    assert(JpusdScsiParseCdb(flush10, sizeof(flush10), 1000, 512, 1024 * 1024, &r) == JpusdScsiParseOk);
    flush10[3] = 1; /* Partial-range flush is deliberately rejected. */
    assert(JpusdScsiParseCdb(flush10, sizeof(flush10), 1000, 512, 1024 * 1024, &r) == JpusdScsiParseInvalidField);

    uint8_t inquiry[6] = {0x12};
    assert(JpusdScsiParseCdb(inquiry, sizeof(inquiry), 1000, 512, 1024 * 1024, &r) == JpusdScsiParseOk);
    inquiry[1] = 0x02; /* EVPD is not implemented. */
    assert(JpusdScsiParseCdb(inquiry, sizeof(inquiry), 1000, 512, 1024 * 1024, &r) == JpusdScsiParseInvalidField);
    inquiry[1] = 0;
    inquiry[3] = 1; /* Reserved byte must be zero. */
    assert(JpusdScsiParseCdb(inquiry, sizeof(inquiry), 1000, 512, 1024 * 1024, &r) == JpusdScsiParseInvalidField);
    inquiry[3] = 0;
    inquiry[5] = 1; /* Control byte is not implemented. */
    assert(JpusdScsiParseCdb(inquiry, sizeof(inquiry), 1000, 512, 1024 * 1024, &r) == JpusdScsiParseInvalidField);

    uint8_t capacity16[16] = {0x9E, 0x10};
    capacity16[10] = 1; /* Reserved byte must be zero. */
    assert(JpusdScsiParseCdb(capacity16, sizeof(capacity16), 1000, 512, 1024 * 1024, &r) == JpusdScsiParseInvalidField);

    FuzzParserDeterministically();
    puts("JPUSD SCSI CDB parser tests passed (250,000 deterministic fuzz cases).");
    return 0;
}

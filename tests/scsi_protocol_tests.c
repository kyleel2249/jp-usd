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

    puts("JPUSD SCSI CDB parser tests passed.");
    return 0;
}

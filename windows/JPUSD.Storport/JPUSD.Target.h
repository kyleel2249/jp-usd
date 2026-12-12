#pragma once
/* Portable virtual SCSI direct-access target: answers discovery commands
 * in place and classifies READ/WRITE/FLUSH for the service transport.
 * No allocation, no I/O, no OS dependencies. */
#include "../JPUSD.Driver/JPUSD.ScsiProtocol.h"

#define JPUSD_TARGET_COMPLETE 0
#define JPUSD_TARGET_READ 1
#define JPUSD_TARGET_WRITE 2
#define JPUSD_TARGET_FLUSH 3

#define JPUSD_SCSI_GOOD 0x00
#define JPUSD_SCSI_CHECK_CONDITION 0x02
#define JPUSD_SENSE_NOT_READY 0x02
#define JPUSD_SENSE_MEDIUM_ERROR 0x03
#define JPUSD_SENSE_ILLEGAL_REQUEST 0x05

#define JPUSD_MAX_TRANSFER_BYTES (64u * 1024u)

typedef struct JPUSD_TARGET_RESULT {
    int Action;
    uint8_t ScsiStatus;
    uint8_t SenseKey;
    uint8_t Asc;
    uint32_t TransferBytes;
    uint64_t Lba;
} JPUSD_TARGET_RESULT;

void JpusdTargetHandle(const uint8_t* Cdb, size_t CdbLength, uint64_t CapacityBlocks,
    uint32_t BlockBytes, uint8_t* Data, uint32_t DataLength, JPUSD_TARGET_RESULT* Result);

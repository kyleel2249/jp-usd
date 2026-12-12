#pragma once
/* Kernel builds must not pull CRT headers, so the few fixed-width names are
 * declared from compiler types instead. */
#ifdef JPUSD_KERNEL
#include <ntddk.h>
typedef unsigned char uint8_t;
typedef unsigned short uint16_t;
typedef unsigned int uint32_t;
typedef unsigned long long uint64_t;
#ifndef UINT32_MAX
#define UINT32_MAX 0xffffffffu
#endif
#ifndef UINT64_MAX
#define UINT64_MAX 0xffffffffffffffffull
#endif
#else
#include <stddef.h>
#include <stdint.h>
#endif

#ifdef __cplusplus
extern "C" {
#endif

typedef enum JPUSD_SCSI_OPERATION {
    JpusdScsiInvalid = 0,
    JpusdScsiTestUnitReady,
    JpusdScsiInquiry,
    JpusdScsiReadCapacity10,
    JpusdScsiReadCapacity16,
    JpusdScsiRead,
    JpusdScsiWrite,
    JpusdScsiSynchronizeCache
} JPUSD_SCSI_OPERATION;

typedef enum JPUSD_SCSI_PARSE_STATUS {
    JpusdScsiParseOk = 0,
    JpusdScsiParseBadLength,
    JpusdScsiParseUnsupported,
    JpusdScsiParseInvalidField,
    JpusdScsiParseOutOfRange,
    JpusdScsiParseTransferTooLarge
} JPUSD_SCSI_PARSE_STATUS;

typedef struct JPUSD_SCSI_REQUEST {
    JPUSD_SCSI_OPERATION Operation;
    uint64_t StartingLba;
    uint32_t BlockCount;
    uint32_t TransferBytes;
} JPUSD_SCSI_REQUEST;

/*
 * Pure CDB validation helper. This routine performs no I/O, allocation, buffer
 * mapping, or device mutation. Callers must still validate SRB/SRBEX transfer
 * lengths and buffer ownership before dispatching a request.
 */
JPUSD_SCSI_PARSE_STATUS JpusdScsiParseCdb(
    const uint8_t* Cdb,
    size_t CdbLength,
    uint64_t CapacityBlocks,
    uint32_t LogicalBlockBytes,
    uint32_t MaximumTransferBytes,
    JPUSD_SCSI_REQUEST* Request);

#ifdef __cplusplus
}
#endif

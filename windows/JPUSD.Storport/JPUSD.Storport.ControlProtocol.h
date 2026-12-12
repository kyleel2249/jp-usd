#pragma once

/*
 * JP-USD Storport service wire contract.
 * Version 1 is the fixed-size status query. Version 2 is the bounded block-I/O
 * transport: the service attaches a backend, then polls with FETCH and answers
 * with COMPLETE. Payload follows the 64-byte header and never exceeds 64 KiB.
 * The service never supplies kernel addresses; requests are named by
 * (SessionId, RequestId, Generation) only.
 */

#define JPUSD_STORPORT_PROTOCOL_VERSION 1u
#define JPUSD_STORPORT_OPERATION_QUERY_STATUS 1u

typedef struct _JPUSD_STORPORT_SERVICE_REQUEST {
    unsigned int Size;
    unsigned int Version;
    unsigned int Operation;
    unsigned int Reserved;
    unsigned long long RequestId;
} JPUSD_STORPORT_SERVICE_REQUEST;

typedef struct _JPUSD_STORPORT_SERVICE_RESPONSE {
    unsigned int Size;
    unsigned int Version;
    unsigned int Status;
    unsigned int AdapterState;
    unsigned int Capabilities;
    unsigned int Reserved;
    unsigned long long RequestId;
    unsigned long long Generation;
} JPUSD_STORPORT_SERVICE_RESPONSE;

#define JPUSD_XFER_VERSION 2u
#define JPUSD_XFER_ATTACH 16u
#define JPUSD_XFER_FETCH 17u
#define JPUSD_XFER_COMPLETE 18u
#define JPUSD_XFER_DETACH 19u

#define JPUSD_XFER_STATUS_OK 0u
#define JPUSD_XFER_STATUS_EMPTY 1u
#define JPUSD_XFER_STATUS_STALE 2u
#define JPUSD_XFER_STATUS_BAD_SESSION 3u
#define JPUSD_XFER_STATUS_ALREADY_ATTACHED 4u
#define JPUSD_XFER_STATUS_IO_ERROR 5u
#define JPUSD_XFER_STATUS_DISABLED 6u

typedef struct _JPUSD_XFER_HEADER {
    unsigned int Size;              /* sizeof(JPUSD_XFER_HEADER) */
    unsigned int Version;           /* JPUSD_XFER_VERSION */
    unsigned int Operation;         /* JPUSD_XFER_* */
    unsigned int Status;            /* JPUSD_XFER_STATUS_* */
    unsigned long long SessionId;
    unsigned long long RequestId;
    unsigned long long Generation;
    unsigned long long Lba;         /* ATTACH: capacity in blocks */
    unsigned int ByteLength;        /* payload bytes described by this message */
    unsigned int BlockSize;         /* ATTACH only */
    unsigned int RequestOperation;  /* FETCH: 1 read, 2 write, 3 flush */
    unsigned int Reserved;
} JPUSD_XFER_HEADER;

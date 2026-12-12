#pragma once

/*
 * JP-USD Storport control-plane wire contract.
 * This is a bounded status/control protocol only. It is not a bulk block-I/O
 * transport and must not be used to move arbitrary READ/WRITE payloads.
 */

#define JPUSD_STORPORT_PROTOCOL_VERSION 1u
#define JPUSD_STORPORT_OPERATION_QUERY_STATUS 1u

typedef struct _JPUSD_STORPORT_SERVICE_REQUEST {
    unsigned long Size;
    unsigned long Version;
    unsigned long Operation;
    unsigned long Reserved;
    unsigned long long RequestId;
} JPUSD_STORPORT_SERVICE_REQUEST;

typedef struct _JPUSD_STORPORT_SERVICE_RESPONSE {
    unsigned long Size;
    unsigned long Version;
    unsigned long Status;
    unsigned long AdapterState;
    unsigned long Capabilities;
    unsigned long Reserved;
    unsigned long long Generation;
} JPUSD_STORPORT_SERVICE_RESPONSE;

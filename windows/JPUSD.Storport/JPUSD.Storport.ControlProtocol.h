#pragma once

/*
 * JP-USD Storport control-plane wire contract.
 * This is a bounded status/control protocol only. It is not a bulk block-I/O
 * transport and must not be used to move arbitrary READ/WRITE payloads.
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

#include <assert.h>
#include <stddef.h>
#include "JPUSD.Storport.ControlProtocol.h"

int main(void)
{
    JPUSD_STORPORT_SERVICE_REQUEST request = {0};
    JPUSD_STORPORT_SERVICE_RESPONSE response = {0};

    assert(sizeof(unsigned int) == 4);
    assert(sizeof(unsigned long long) == 8);
    assert(sizeof(request) == 24);
    assert(sizeof(response) == 40);

    request.Size = (unsigned int)sizeof(request);
    request.Version = JPUSD_STORPORT_PROTOCOL_VERSION;
    request.Operation = JPUSD_STORPORT_OPERATION_QUERY_STATUS;
    request.RequestId = 1;
    assert(request.Size == 24);
    assert(request.Version == 1);
    assert(request.Operation == JPUSD_STORPORT_OPERATION_QUERY_STATUS);
    assert(request.RequestId != 0);

    response.Size = (unsigned int)sizeof(response);
    response.Version = JPUSD_STORPORT_PROTOCOL_VERSION;
    response.Status = 0;
    response.Capabilities = 0;
    response.RequestId = request.RequestId;
    assert(response.Size == 40);
    assert(response.Version == request.Version);
    assert(response.Capabilities == 0);
    assert(response.RequestId == request.RequestId);

    /* Version-2 bulk data-plane ABI: all offsets are shared with the .NET worker. */
    {
        JPUSD_XFER_HEADER transfer = {0};
        assert(sizeof(transfer) == 64);
        assert(offsetof(JPUSD_XFER_HEADER, SessionId) == 16);
        assert(offsetof(JPUSD_XFER_HEADER, RequestId) == 24);
        assert(offsetof(JPUSD_XFER_HEADER, Generation) == 32);
        assert(offsetof(JPUSD_XFER_HEADER, Lba) == 40);
        assert(offsetof(JPUSD_XFER_HEADER, ByteLength) == 48);
        assert(offsetof(JPUSD_XFER_HEADER, BlockSize) == 52);
        assert(offsetof(JPUSD_XFER_HEADER, RequestOperation) == 56);
        assert(offsetof(JPUSD_XFER_HEADER, Reserved) == 60);
        transfer.Size = sizeof(transfer);
        transfer.Version = JPUSD_XFER_VERSION;
        transfer.Operation = JPUSD_XFER_FETCH;
        transfer.SessionId = 7;
        transfer.RequestId = 11;
        transfer.Generation = 13;
        transfer.Lba = 17;
        transfer.ByteLength = 4096;
        transfer.BlockSize = 4096;
        transfer.RequestOperation = 1;
        assert(transfer.Size == 64 && transfer.Version == 2);
        assert(transfer.Operation == JPUSD_XFER_FETCH);
        assert(transfer.SessionId == 7 && transfer.RequestId == 11);
        assert(transfer.Generation == 13 && transfer.Lba == 17);
        assert(transfer.ByteLength == 4096 && transfer.BlockSize == 4096);
        assert(transfer.RequestOperation == 1);
        assert(JPUSD_XFER_ATTACH == 16 && JPUSD_XFER_FETCH == 17);
        assert(JPUSD_XFER_COMPLETE == 18 && JPUSD_XFER_DETACH == 19);
        assert(JPUSD_XFER_STATUS_DISABLED == 6);
    }
    return 0;
}

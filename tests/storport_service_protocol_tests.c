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
    return 0;
}

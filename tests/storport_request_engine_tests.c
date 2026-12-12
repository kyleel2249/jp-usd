#include <windows.h>
#include <stdio.h>
#include "../windows/JPUSD.Storport/JPUSD.RequestEngine.h"
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL %s:%d: %s\n",__FILE__,__LINE__,#x); return 1; } } while (0)
int main(void) {
 JPUSD_REQUEST_SLOT s; JpusdRequestSlotInitialize(&s);
 CHECK(JpusdRequestReadState(&s)==JPUSD_REQUEST_STATE_FREE);
 CHECK(JpusdRequestTryPublish(&s,10,1,JPUSD_REQUEST_OP_READ,8,4096,NULL));
 CHECK(!JpusdRequestTryPublish(&s,11,1,JPUSD_REQUEST_OP_READ,16,4096,NULL));
 CHECK(!JpusdRequestTryBeginCompletion(&s,9,1));
 CHECK(JpusdRequestTryBeginCompletion(&s,10,1));
 CHECK(!JpusdRequestTryCancel(&s,10,1)); CHECK(!JpusdRequestTryTimeout(&s,10,1));
 CHECK(JpusdRequestFinishCompletion(&s)); CHECK(!JpusdRequestFinishCompletion(&s));
 CHECK(JpusdRequestTryRelease(&s));
 CHECK(JpusdRequestTryPublish(&s,12,2,JPUSD_REQUEST_OP_WRITE,32,512,NULL));
 CHECK(!JpusdRequestTryCancel(&s,12,1)); CHECK(JpusdRequestTryCancel(&s,12,2));
 CHECK(!JpusdRequestTryBeginCompletion(&s,12,2)); CHECK(JpusdRequestTryRelease(&s));
 CHECK(JpusdRequestTryPublish(&s,13,2,JPUSD_REQUEST_OP_READ,0,512,NULL));
 CHECK(JpusdRequestTryTimeout(&s,13,2)); CHECK(!JpusdRequestTryAbort(&s,13,2)); CHECK(JpusdRequestTryRelease(&s));
 CHECK(JpusdRequestTryPublish(&s,14,3,JPUSD_REQUEST_OP_FLUSH,0,0,NULL));
 CHECK(JpusdRequestTryReset(&s,14,3)); CHECK(JpusdRequestTryRelease(&s));
 CHECK(!JpusdRequestTryPublish(&s,0,1,JPUSD_REQUEST_OP_READ,0,512,NULL));
 CHECK(!JpusdRequestTryPublish(&s,15,1,JPUSD_REQUEST_OP_FLUSH,0,512,NULL));
 puts("Storport request lifecycle tests passed."); return 0;
}

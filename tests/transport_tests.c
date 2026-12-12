/* Host tests for JPUSD.Transport (built with tests/shim/windows.h on Linux). */
#define JPUSD_REQUEST_ENGINE_USER_TEST 1
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "../windows/JPUSD.Storport/JPUSD.Transport.h"

static int failures;
#define CHECK(c) do { if (!(c)) { printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #c); failures++; } } while (0)

typedef struct { int count[8]; PVOID seen[256]; int n; ULONG lastReason; } RC;
static VOID reclaim(PVOID ctx, PSCSI_REQUEST_BLOCK srb, ULONGLONG id, ULONG reason)
{
    RC *r = ctx; (void)id;
    for (int i = 0; i < r->n; i++) if (r->seen[i] == srb) { r->count[7]++; } /* double completion */
    if (r->n < 256) r->seen[r->n++] = srb;
    r->count[reason]++; r->lastReason = reason;
}
static JPUSD_TRANSPORT T;
static char srbs[256];

static void fresh(RC *r) { memset(r, 0, sizeof *r); JpusdTransportInitialize(&T); JpusdTransportStart(&T); }

static void test_roundtrip(void)
{
    RC r; JPUSD_TRANSPORT_DESCRIPTOR d; ULONGLONG id;
    fresh(&r);
    CHECK(JpusdTransportSubmit(&T, JPUSD_REQUEST_OP_READ, 100, 4096, &srbs[0], 1, &id) == JPUSD_TRANSPORT_OK);
    CHECK(JpusdTransportComplete(&T, id, T.Generation, reclaim, &r) == JPUSD_TRANSPORT_STALE); /* not dispatched */
    CHECK(JpusdTransportPull(&T, &d) == JPUSD_TRANSPORT_OK);
    CHECK(d.RequestId == id && d.StartingLba == 100 && d.ByteLength == 4096 && d.Operation == JPUSD_REQUEST_OP_READ);
    CHECK(JpusdTransportPull(&T, &d) == JPUSD_TRANSPORT_EMPTY);
    CHECK(JpusdTransportComplete(&T, id, T.Generation + 1, reclaim, &r) == JPUSD_TRANSPORT_STALE); /* wrong gen */
    CHECK(JpusdTransportComplete(&T, id, T.Generation, reclaim, &r) == JPUSD_TRANSPORT_OK);
    CHECK(JpusdTransportComplete(&T, id, T.Generation, reclaim, &r) == JPUSD_TRANSPORT_STALE); /* duplicate */
    CHECK(r.count[JPUSD_REASON_COMPLETED] == 1 && r.count[7] == 0);
}

static void test_bounded(void)
{
    RC r; ULONGLONG id; fresh(&r);
    for (unsigned i = 0; i < JPUSD_TRANSPORT_MAX_SLOTS; i++)
        CHECK(JpusdTransportSubmit(&T, JPUSD_REQUEST_OP_WRITE, i, 512, &srbs[i], 1, &id) == JPUSD_TRANSPORT_OK);
    CHECK(JpusdTransportSubmit(&T, JPUSD_REQUEST_OP_WRITE, 999, 512, &srbs[200], 1, &id) == JPUSD_TRANSPORT_FULL);
    CHECK(JpusdTransportSubmit(&T, JPUSD_REQUEST_OP_READ, 0, 0, &srbs[201], 1, &id) != JPUSD_TRANSPORT_OK);
    CHECK(JpusdTransportReset(&T, reclaim, &r) == JPUSD_TRANSPORT_MAX_SLOTS);
    CHECK(r.count[JPUSD_REASON_RESET] == JPUSD_TRANSPORT_MAX_SLOTS && r.count[7] == 0);
}

static void test_cancel_timeout(void)
{
    RC r; JPUSD_TRANSPORT_DESCRIPTOR d; ULONGLONG a, b, c; fresh(&r);
    JpusdTransportSubmit(&T, JPUSD_REQUEST_OP_READ, 1, 512, &srbs[1], 10, &a);
    JpusdTransportSubmit(&T, JPUSD_REQUEST_OP_READ, 2, 512, &srbs[2], 20, &b);
    JpusdTransportSubmit(&T, JPUSD_REQUEST_OP_FLUSH, 0, 0, &srbs[3], 30, &c);
    CHECK(JpusdTransportCancelSrb(&T, &srbs[2], reclaim, &r) == 1);
    CHECK(JpusdTransportCancelSrb(&T, &srbs[2], reclaim, &r) == 0);
    CHECK(JpusdTransportPull(&T, &d) == JPUSD_TRANSPORT_OK && d.RequestId == a); /* b removed from queue */
    CHECK(JpusdTransportPull(&T, &d) == JPUSD_TRANSPORT_OK && d.RequestId == c);
    CHECK(JpusdTransportSweepTimeouts(&T, 35, 100, reclaim, &r) == 0);
    CHECK(JpusdTransportSweepTimeouts(&T, 120, 100, reclaim, &r) == 1); /* only a (tick 10) */
    CHECK(JpusdTransportComplete(&T, a, T.Generation, reclaim, &r) == JPUSD_TRANSPORT_STALE); /* late completion rejected */
    CHECK(JpusdTransportComplete(&T, c, T.Generation, reclaim, &r) == JPUSD_TRANSPORT_OK);
    CHECK(r.count[JPUSD_REASON_CANCELLED] == 1 && r.count[JPUSD_REASON_TIMED_OUT] == 1 &&
          r.count[JPUSD_REASON_COMPLETED] == 1 && r.count[7] == 0);
}

static void test_reset_generation(void)
{
    RC r; JPUSD_TRANSPORT_DESCRIPTOR d; ULONGLONG id, old; ULONGLONG g; fresh(&r);
    JpusdTransportSubmit(&T, JPUSD_REQUEST_OP_READ, 5, 512, &srbs[5], 1, &id);
    JpusdTransportPull(&T, &d); old = id; g = T.Generation;
    CHECK(JpusdTransportReset(&T, reclaim, &r) == 1);
    CHECK(JpusdTransportSubmit(&T, JPUSD_REQUEST_OP_READ, 5, 512, &srbs[6], 1, &id) == JPUSD_TRANSPORT_STOPPED);
    JpusdTransportStart(&T);
    CHECK(T.Generation == g + 1);
    CHECK(JpusdTransportComplete(&T, old, g, reclaim, &r) == JPUSD_TRANSPORT_STALE); /* pre-reset service reply */
    CHECK(JpusdTransportSubmit(&T, JPUSD_REQUEST_OP_READ, 5, 512, &srbs[6], 1, &id) == JPUSD_TRANSPORT_OK);
    CHECK(id != old);
    CHECK(r.count[JPUSD_REASON_RESET] == 1 && r.count[JPUSD_REASON_COMPLETED] == 0);
}

static void test_backend_failure(void)
{
    RC r; JPUSD_TRANSPORT_DESCRIPTOR d; ULONGLONG id; fresh(&r);
    CHECK(JpusdTransportSubmit(&T, JPUSD_REQUEST_OP_WRITE, 0, 512, &srbs[9], 1, &id) == JPUSD_TRANSPORT_OK);
    CHECK(JpusdTransportPull(&T, &d) == JPUSD_TRANSPORT_OK);
    CHECK(JpusdTransportCompleteWithStatus(&T, id, T.Generation, 5, reclaim, &r) == JPUSD_TRANSPORT_OK);
    CHECK(r.count[JPUSD_REASON_FAILED] == 1 && r.count[JPUSD_REASON_COMPLETED] == 0);
    CHECK(JpusdTransportComplete(&T, id, T.Generation, reclaim, &r) == JPUSD_TRANSPORT_STALE);
    CHECK(r.count[7] == 0);
}

/* Deterministic randomized model check: every submitted SRB is reclaimed
 * exactly once and never while not outstanding. */
static int outstanding[256];
static int dup_or_unknown;
static VOID reclaim_model(PVOID ctx, PSCSI_REQUEST_BLOCK srb, ULONGLONG id, ULONG reason)
{
    int idx = (int)((char *)srb - srbs); (void)ctx; (void)id; (void)reason;
    if (idx < 0 || idx >= 256 || !outstanding[idx]) dup_or_unknown++;
    else outstanding[idx] = 0;
}

static void test_random_exactly_once(void)
{
    JPUSD_TRANSPORT_DESCRIPTOR d; ULONGLONG id, ids[512]; unsigned s = 12345; ULONGLONG tick = 0;
    int nid = 0, total_submit = 0; RC r; fresh(&r); memset(outstanding, 0, sizeof outstanding);
    for (int step = 0; step < 300000; step++) {
        s = s * 1103515245u + 12345u; unsigned a = (s >> 16) % 10; unsigned pick = (s >> 8) % 256; tick++;
        if (a < 4) {
            if (!outstanding[pick] && JpusdTransportSubmit(&T, JPUSD_REQUEST_OP_WRITE, step, 512, &srbs[pick], tick, &id) == JPUSD_TRANSPORT_OK) {
                outstanding[pick] = 1; total_submit++;
                ids[nid++ % 512] = id;
            }
        } else if (a < 6) {
            if (JpusdTransportPull(&T, &d) == JPUSD_TRANSPORT_OK)
                JpusdTransportComplete(&T, d.RequestId, d.Generation, reclaim_model, NULL);
        }
        else if (a == 6) JpusdTransportCancelSrb(&T, &srbs[pick], reclaim_model, NULL);
        else if (a == 7) JpusdTransportSweepTimeouts(&T, tick, 50, reclaim_model, NULL);
        else if (a == 8 && nid) JpusdTransportComplete(&T, ids[(s >> 4) % (nid < 512 ? nid : 512)], T.Generation, reclaim_model, NULL);
        else if (step % 5000 == 0) { JpusdTransportReset(&T, reclaim_model, NULL); JpusdTransportStart(&T); }
    }
    JpusdTransportReset(&T, reclaim_model, NULL);
    int left = 0; for (int i = 0; i < 256; i++) left += outstanding[i];
    CHECK(dup_or_unknown == 0);
    CHECK(left == 0);
    CHECK(total_submit > 1000);
}

int main(void)
{
    test_roundtrip(); test_bounded(); test_cancel_timeout(); test_reset_generation(); test_backend_failure(); test_random_exactly_once();
    if (failures) { printf("%d failure(s)\n", failures); return 1; }
    printf("transport tests passed\n"); return 0;
}

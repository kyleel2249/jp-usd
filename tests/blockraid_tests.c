/* Host tests for the block RAID core: model comparison, degraded operation,
 * mid-operation member failure, crash/write-hole recovery, generation fencing,
 * superblock damage and rebuild. Built with ASan/UBSan by run_native_tests.sh. */
#include "JPUSD.BlockRaid.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define SS 512u
#define CHUNK 8u
#define ROWS 24u
#define MSECT (JPR_META_SECTORS + ROWS * CHUNK)

static int g_checks;
#define CHECK(c) do { g_checks++; if (!(c)) { \
    fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); exit(1);} } while (0)

typedef struct {
    uint8_t *mem;
    int dead;                 /* every op returns JPR_E_IO */
    long fail_write_after;    /* writes until the injected failure; <0 = never */
    long fail_read_after;
} dev_t_;

typedef struct {
    dev_t_ dev[JPR_MAX_MEMBERS];
    uint8_t dirty[ROWS];
    long cut_after;           /* total member writes before power cut; <0 = never */
    int cut_applies;          /* cut write reaches the media before the abort */
    int cut_fired;
} world;

typedef struct { world *w; uint32_t i; } mctx;
static mctx g_ctx[JPR_MAX_MEMBERS];

static int d_read(void *c, uint64_t lba, uint32_t n, void *buf)
{
    mctx *x = c; dev_t_ *d = &x->w->dev[x->i];
    if (x->w->cut_fired) return JPR_E_ABORT;
    if (d->dead) return JPR_E_IO;
    if (d->fail_read_after == 0) return JPR_E_IO;
    if (d->fail_read_after > 0) d->fail_read_after--;
    CHECK(lba + n <= MSECT);
    memcpy(buf, d->mem + lba * SS, (size_t)n * SS);
    return JPR_OK;
}

static int d_write(void *c, uint64_t lba, uint32_t n, const void *buf)
{
    mctx *x = c; dev_t_ *d = &x->w->dev[x->i];
    world *w = x->w;
    if (w->cut_fired) return JPR_E_ABORT;
    if (d->dead) return JPR_E_IO;
    if (d->fail_write_after == 0) return JPR_E_IO;
    if (d->fail_write_after > 0) d->fail_write_after--;
    CHECK(lba + n <= MSECT);
    if (w->cut_after == 0) {
        w->cut_fired = 1;
        if (w->cut_applies) memcpy(d->mem + lba * SS, buf, (size_t)n * SS);
        return JPR_E_ABORT;
    }
    if (w->cut_after > 0) w->cut_after--;
    memcpy(d->mem + lba * SS, buf, (size_t)n * SS);
    return JPR_OK;
}

static int d_flush(void *c)
{
    mctx *x = c;
    if (x->w->cut_fired) return JPR_E_ABORT;
    return x->w->dev[x->i].dead ? JPR_E_IO : JPR_OK;
}

static int i_mark(void *c, uint64_t row) { world *w = c; if (w->cut_fired) return JPR_E_ABORT; CHECK(row < ROWS); w->dirty[row] = 1; return JPR_OK; }
static int i_clear(void *c, uint64_t row) { world *w = c; if (w->cut_fired) return JPR_E_ABORT; CHECK(row < ROWS); w->dirty[row] = 0; return JPR_OK; }
static int i_next(void *c, uint64_t from, uint64_t *row)
{
    world *w = c;
    for (uint64_t r = from; r < ROWS; r++) if (w->dirty[r]) { *row = r; return 1; }
    return 0;
}

static const uint8_t UUID[16] = {1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16};

static void world_init(world *w, uint32_t n)
{
    memset(w, 0, sizeof(*w));
    w->cut_after = -1;
    for (uint32_t i = 0; i < n; i++) {
        w->dev[i].mem = calloc(MSECT, SS);
        CHECK(w->dev[i].mem);
        w->dev[i].fail_write_after = -1;
        w->dev[i].fail_read_after = -1;
        g_ctx[i].w = w; g_ctx[i].i = i;
    }
}
static void world_free(world *w, uint32_t n) { for (uint32_t i = 0; i < n; i++) free(w->dev[i].mem); }

static uint8_t g_scratch[3 * CHUNK * SS];

static void make_cfg(jpr_config *c, world *w, int level, uint32_t n)
{
    memset(c, 0, sizeof(*c));
    c->level = level; c->members = n; c->sector_size = SS; c->chunk_sectors = CHUNK;
    c->member_sectors = MSECT; memcpy(c->uuid, UUID, 16);
    for (uint32_t i = 0; i < n; i++) {
        c->io[i].read = d_read; c->io[i].write = d_write; c->io[i].flush = d_flush; c->io[i].ctx = &g_ctx[i];
    }
    c->intent.mark = i_mark; c->intent.clear = i_clear; c->intent.next_dirty = i_next; c->intent.ctx = w;
}

static void open_fmt(jpr_array *a, world *w, int level, uint32_t n)
{
    jpr_config c; make_cfg(&c, w, level, n);
    CHECK(jpr_open(a, &c, g_scratch, sizeof(g_scratch)) == JPR_OK);
    CHECK(jpr_format(a) == JPR_OK);
}

/* ---- reference model ------------------------------------------------- */
static uint8_t *g_model;
static uint64_t g_cap;
static uint64_t g_rng = 88172645463325252ull;
static uint32_t rnd(void) { g_rng ^= g_rng << 13; g_rng ^= g_rng >> 7; g_rng ^= g_rng << 17; return (uint32_t)(g_rng >> 11); }

static void model_reset(const jpr_array *a)
{
    free(g_model);
    g_cap = jpr_capacity_sectors(a);
    g_model = calloc(g_cap, SS);
    CHECK(g_model);
}

static void rand_io(jpr_array *a, int writes_only)
{
    uint32_t n = 1 + rnd() % (CHUNK * 3);
    uint64_t lba = rnd() % g_cap;
    if (n > g_cap - lba) n = (uint32_t)(g_cap - lba);
    uint8_t *buf = malloc((size_t)n * SS);
    if (writes_only || rnd() % 2) {
        for (size_t i = 0; i < (size_t)n * SS; i++) buf[i] = (uint8_t)rnd();
        CHECK(jpr_write(a, lba, n, buf) == JPR_OK);
        memcpy(g_model + lba * SS, buf, (size_t)n * SS);
    } else {
        CHECK(jpr_read(a, lba, n, buf) == JPR_OK);
        CHECK(memcmp(buf, g_model + lba * SS, (size_t)n * SS) == 0);
    }
    free(buf);
}

static void verify_all(jpr_array *a)
{
    uint8_t *buf = malloc((size_t)g_cap * SS);
    CHECK(jpr_read(a, 0, (uint32_t)g_cap, buf) == JPR_OK);
    CHECK(memcmp(buf, g_model, (size_t)g_cap * SS) == 0);
    free(buf);
}

static void scrub_clean(jpr_array *a)
{
    uint64_t bad = 99;
    CHECK(jpr_scrub(a, 0, &bad) == JPR_OK);
    CHECK(bad == 0);
}

/* ---- tests ----------------------------------------------------------- */

static void test_geometry_and_validation(void)
{
    world w; world_init(&w, 5);
    jpr_config c; jpr_array a;
    make_cfg(&c, &w, JPR_RAID5, 4);
    CHECK(jpr_open(&a, &c, g_scratch, sizeof(g_scratch)) == JPR_OK);
    CHECK(jpr_capacity_sectors(&a) == (uint64_t)ROWS * CHUNK * 3);
    make_cfg(&c, &w, JPR_RAID1, 3);
    CHECK(jpr_open(&a, &c, g_scratch, sizeof(g_scratch)) == JPR_OK);
    CHECK(jpr_capacity_sectors(&a) == (uint64_t)ROWS * CHUNK);
    make_cfg(&c, &w, JPR_RAID5, 2); CHECK(jpr_open(&a, &c, g_scratch, sizeof(g_scratch)) == JPR_E_PARAM);
    make_cfg(&c, &w, JPR_RAID1, 1); CHECK(jpr_open(&a, &c, g_scratch, sizeof(g_scratch)) == JPR_E_PARAM);
    make_cfg(&c, &w, 6, 4);        CHECK(jpr_open(&a, &c, g_scratch, sizeof(g_scratch)) == JPR_E_PARAM);
    make_cfg(&c, &w, JPR_RAID5, 4); c.sector_size = 1024; CHECK(jpr_open(&a, &c, g_scratch, sizeof(g_scratch)) == JPR_E_PARAM);
    make_cfg(&c, &w, JPR_RAID5, 4); c.chunk_sectors = 0;  CHECK(jpr_open(&a, &c, g_scratch, sizeof(g_scratch)) == JPR_E_PARAM);
    make_cfg(&c, &w, JPR_RAID5, 4); c.member_sectors = JPR_META_SECTORS; CHECK(jpr_open(&a, &c, g_scratch, sizeof(g_scratch)) == JPR_E_PARAM);
    make_cfg(&c, &w, JPR_RAID5, 4); CHECK(jpr_open(&a, &c, g_scratch, 10) == JPR_E_PARAM);
    make_cfg(&c, &w, JPR_RAID5, 4); c.io[2].write = NULL; CHECK(jpr_open(&a, &c, g_scratch, sizeof(g_scratch)) == JPR_E_PARAM);
    make_cfg(&c, &w, JPR_RAID5, 4); c.intent.mark = NULL; CHECK(jpr_open(&a, &c, g_scratch, sizeof(g_scratch)) == JPR_E_PARAM);
    open_fmt(&a, &w, JPR_RAID5, 4);
    uint8_t buf[SS];
    CHECK(jpr_read(&a, jpr_capacity_sectors(&a), 1, buf) == JPR_E_RANGE);
    CHECK(jpr_read(&a, jpr_capacity_sectors(&a) - 1, 2, buf) == JPR_E_RANGE);
    CHECK(jpr_write(&a, 0, 0, buf) == JPR_E_RANGE);
    world_free(&w, 5);
}

static void test_model(int level, uint32_t n)
{
    world w; world_init(&w, n);
    jpr_array a; open_fmt(&a, &w, level, n);
    model_reset(&a);
    /* format leaves data undefined; establish known contents first */
    uint8_t *z = calloc(g_cap, SS);
    CHECK(jpr_write(&a, 0, (uint32_t)g_cap, z) == JPR_OK);
    free(z);
    for (int i = 0; i < 1500; i++) {
        rand_io(&a, 0);
        if (i % 97 == 0) CHECK(jpr_flush(&a) == JPR_OK);
    }
    verify_all(&a);
    CHECK(jpr_flush(&a) == JPR_OK);
    scrub_clean(&a);
    for (uint32_t r = 0; r < ROWS; r++) CHECK(w.dirty[r] == 0);
    world_free(&w, n);
}

static void test_degraded_and_rebuild(int level, uint32_t n)
{
    for (uint32_t victim = 0; victim < n; victim++) {
        world w; world_init(&w, n);
        jpr_array a; open_fmt(&a, &w, level, n);
        model_reset(&a);
        uint8_t *z = calloc(g_cap, SS);
        CHECK(jpr_write(&a, 0, (uint32_t)g_cap, z) == JPR_OK);
        free(z);
        for (int i = 0; i < 200; i++) rand_io(&a, 0);
        CHECK(jpr_flush(&a) == JPR_OK);

        w.dev[victim].dead = 1;
        for (int i = 0; i < 400; i++) rand_io(&a, 0);   /* discovers the failure mid-stream */
        CHECK(jpr_member_state(&a, victim) == JPR_MEMBER_FAILED);
        CHECK(jpr_online_members(&a) == n - 1u);
        verify_all(&a);
        CHECK(jpr_flush(&a) == JPR_OK);

        /* replacement device with garbage contents */
        memset(w.dev[victim].mem, 0xA5, (size_t)MSECT * SS);
        w.dev[victim].dead = 0;
        jpr_member_io io = a.cfg.io[victim];
        CHECK(jpr_replace_member(&a, victim, &io) == JPR_OK);
        CHECK(jpr_rebuild(&a, victim) == JPR_OK);
        CHECK(jpr_online_members(&a) == n);
        verify_all(&a);
        scrub_clean(&a);

        /* the rebuilt member must now be sufficient on its own: lose another one */
        uint32_t other = (victim + 1u) % n;
        w.dev[other].dead = 1;
        verify_all(&a);
        world_free(&w, n);
    }
}

static void test_failure_during_operation(int level, uint32_t n)
{
    for (long k = 0; k < 40; k++) {
        world w; world_init(&w, n);
        jpr_array a; open_fmt(&a, &w, level, n);
        model_reset(&a);
        uint8_t *z = calloc(g_cap, SS);
        CHECK(jpr_write(&a, 0, (uint32_t)g_cap, z) == JPR_OK);
        free(z);
        uint32_t v = (uint32_t)(rnd() % n);
        if (k & 1) w.dev[v].fail_write_after = k; else w.dev[v].fail_read_after = k;
        for (int i = 0; i < 150; i++) rand_io(&a, 0);
        verify_all(&a);
        CHECK(jpr_flush(&a) == JPR_OK);
        world_free(&w, n);
    }
}

static void test_array_failure(void)
{
    world w; world_init(&w, 4);
    jpr_array a; open_fmt(&a, &w, JPR_RAID5, 4);
    uint8_t buf[SS] = {0};
    CHECK(jpr_write(&a, 0, 1, buf) == JPR_OK);
    w.dev[0].dead = 1; w.dev[1].dead = 1;
    uint8_t *big = calloc(CHUNK * 3, SS);
    CHECK(jpr_write(&a, 0, CHUNK * 3, big) != JPR_OK);
    free(big);
    CHECK(jpr_read(&a, 0, 1, buf) == JPR_E_FAILED);
    CHECK(jpr_write(&a, 0, 1, buf) == JPR_E_FAILED);
    world_free(&w, 4);

    world_init(&w, 2);
    open_fmt(&a, &w, JPR_RAID1, 2);
    w.dev[0].dead = 1; w.dev[1].dead = 1;
    CHECK(jpr_write(&a, 0, 1, buf) != JPR_OK);
    CHECK(jpr_read(&a, 0, 1, buf) == JPR_E_FAILED);
    world_free(&w, 2);
}

/* Power cut after every possible member write, both "cut write lost" and
 * "cut write landed". After reassembly and recovery the array must be
 * internally consistent and every chunk must hold old or new data. */
static void test_crash_recovery(int level, uint32_t n)
{
    long inconsistent_without_recovery = 0;
    for (int applies = 0; applies < 2; applies++)
    for (long cut = 0; cut < 16; cut++) {
        world w; world_init(&w, n);
        jpr_array a; open_fmt(&a, &w, level, n);
        model_reset(&a);
        uint8_t *old = calloc(g_cap, SS), *neu = calloc(CHUNK * 2, SS);
        for (size_t i = 0; i < (size_t)g_cap * SS; i++) old[i] = (uint8_t)(rnd() | 1u);
        CHECK(jpr_write(&a, 0, (uint32_t)g_cap, old) == JPR_OK);
        CHECK(jpr_flush(&a) == JPR_OK);
        for (size_t i = 0; i < (size_t)CHUNK * 2 * SS; i++) neu[i] = (uint8_t)(rnd() | 2u);

        w.cut_after = cut; w.cut_applies = applies;
        int rc = jpr_write(&a, CHUNK - 3, CHUNK + 5, neu);   /* spans two chunks */
        if (!w.cut_fired) { CHECK(rc == JPR_OK); world_free(&w, n); free(old); free(neu); continue; }
        CHECK(rc == JPR_E_ABORT);

        /* "reboot": new array object over the same media and intent store */
        w.cut_fired = 0; w.cut_after = -1;
        jpr_array b; jpr_config c; make_cfg(&c, &w, level, n);
        CHECK(jpr_open(&b, &c, g_scratch, sizeof(g_scratch)) == JPR_OK);
        CHECK(jpr_assemble(&b) == JPR_OK);
        uint64_t pre = 0;
        if (jpr_scrub(&b, 0, &pre) == JPR_OK && pre) inconsistent_without_recovery++;
        uint64_t lost = 1;
        CHECK(jpr_recover(&b, &lost) == JPR_OK);
        CHECK(lost == 0);
        scrub_clean(&b);
        for (uint32_t r = 0; r < ROWS; r++) CHECK(w.dirty[r] == 0);

        /* each affected sector is entirely old or entirely new */
        uint8_t got[SS];
        for (uint32_t s = 0; s < CHUNK + 5; s++) {
            uint64_t lba = CHUNK - 3 + s;
            CHECK(jpr_read(&b, lba, 1, got) == JPR_OK);
            int is_old = memcmp(got, old + lba * SS, SS) == 0;
            int is_new = memcmp(got, neu + (size_t)s * SS, SS) == 0;
            CHECK(is_old || is_new);
        }
        /* untouched sectors unchanged */
        for (uint64_t lba = 0; lba < g_cap; lba++) {
            if (lba >= CHUNK - 3 && lba < CHUNK - 3 + CHUNK + 5) continue;
            CHECK(jpr_read(&b, lba, 1, got) == JPR_OK);
            CHECK(memcmp(got, old + lba * SS, SS) == 0);
        }
        world_free(&w, n); free(old); free(neu);
    }
    /* the test must be able to see the write hole it claims to close */
    CHECK(level == JPR_RAID1 || inconsistent_without_recovery > 0);
}

static void test_generation_fencing(int level, uint32_t n)
{
    world w; world_init(&w, n);
    jpr_array a; open_fmt(&a, &w, level, n);
    model_reset(&a);
    uint8_t *z = calloc(g_cap, SS);
    CHECK(jpr_write(&a, 0, (uint32_t)g_cap, z) == JPR_OK);
    free(z);
    CHECK(jpr_flush(&a) == JPR_OK);

    w.dev[1].dead = 1;                               /* member 1 drops out */
    for (int i = 0; i < 60; i++) rand_io(&a, 1);
    CHECK(jpr_flush(&a) == JPR_OK);
    CHECK(jpr_member_state(&a, 1) == JPR_MEMBER_FAILED);

    w.dev[1].dead = 0;                               /* it comes back, stale */
    jpr_array b; jpr_config c; make_cfg(&c, &w, level, n);
    CHECK(jpr_open(&b, &c, g_scratch, sizeof(g_scratch)) == JPR_OK);
    CHECK(jpr_assemble(&b) == JPR_OK);
    CHECK(jpr_member_state(&b, 1) == JPR_MEMBER_FAILED);   /* fenced, not trusted */
    verify_all(&b);
    world_free(&w, n);
}

static void test_superblock_damage(void)
{
    world w; world_init(&w, 3);
    jpr_array a; open_fmt(&a, &w, JPR_RAID5, 3);
    jpr_config c; jpr_array b;
    memset(w.dev[0].mem, 0xFF, SS);                      /* copy 0 of member 0 */
    make_cfg(&c, &w, JPR_RAID5, 3);
    CHECK(jpr_open(&b, &c, g_scratch, sizeof(g_scratch)) == JPR_OK);
    CHECK(jpr_assemble(&b) == JPR_OK);
    CHECK(jpr_online_members(&b) == 3);                  /* copy 1 survives */
    memset(w.dev[0].mem, 0xFF, 2 * SS);                  /* both copies */
    CHECK(jpr_open(&b, &c, g_scratch, sizeof(g_scratch)) == JPR_OK);
    CHECK(jpr_assemble(&b) == JPR_OK);
    CHECK(jpr_online_members(&b) == 2);
    CHECK(jpr_member_state(&b, 0) == JPR_MEMBER_FAILED);
    memset(w.dev[1].mem, 0xFF, 2 * SS);                  /* second member lost */
    CHECK(jpr_open(&b, &c, g_scratch, sizeof(g_scratch)) == JPR_OK);
    CHECK(jpr_assemble(&b) == JPR_E_FAILED);
    /* foreign array UUID is rejected */
    open_fmt(&a, &w, JPR_RAID5, 3);
    c.uuid[0] ^= 0xFF;
    CHECK(jpr_open(&b, &c, g_scratch, sizeof(g_scratch)) == JPR_OK);
    CHECK(jpr_assemble(&b) == JPR_E_FAILED);
    world_free(&w, 3);
}

static void test_scrub_repair(void)
{
    world w; world_init(&w, 4);
    jpr_array a; open_fmt(&a, &w, JPR_RAID5, 4);
    model_reset(&a);
    uint8_t *z = calloc(g_cap, SS);
    CHECK(jpr_write(&a, 0, (uint32_t)g_cap, z) == JPR_OK);
    free(z);
    CHECK(jpr_flush(&a) == JPR_OK);
    w.dev[2].mem[(JPR_META_SECTORS + 3 * CHUNK) * SS + 7] ^= 0x40; /* silent corruption */
    uint64_t bad = 0;
    CHECK(jpr_scrub(&a, 0, &bad) == JPR_OK);
    CHECK(bad == 1);
    CHECK(jpr_scrub(&a, 1, &bad) == JPR_OK);
    CHECK(bad == 1);
    scrub_clean(&a);
    w.dev[0].dead = 1;
    uint8_t buf[SS];
    CHECK(jpr_read(&a, 0, 1, buf) == JPR_OK);
    CHECK(jpr_scrub(&a, 0, &bad) == JPR_E_STATE);        /* refuses while degraded */
    world_free(&w, 4);
}

static void test_rebuild_failure(void)
{
    world w; world_init(&w, 3);
    jpr_array a; open_fmt(&a, &w, JPR_RAID5, 3);
    w.dev[0].dead = 1;
    uint8_t buf[SS] = {0};
    CHECK(jpr_write(&a, 0, 1, buf) == JPR_OK);
    CHECK(jpr_member_state(&a, 0) == JPR_MEMBER_FAILED);
    CHECK(jpr_rebuild(&a, 1) == JPR_E_STATE);            /* not a failed member */
    w.dev[0].dead = 0; w.dev[0].fail_write_after = 5;    /* replacement dies mid-rebuild */
    jpr_member_io io = a.cfg.io[0];
    CHECK(jpr_replace_member(&a, 0, &io) == JPR_OK);
    CHECK(jpr_rebuild(&a, 0) == JPR_E_IO);
    CHECK(jpr_member_state(&a, 0) == JPR_MEMBER_FAILED);
    CHECK(jpr_read(&a, 0, 1, buf) == JPR_OK);            /* still served degraded */
    world_free(&w, 3);
}

int main(void)
{
    test_geometry_and_validation();
    int levels[] = { JPR_RAID1, JPR_RAID1, JPR_RAID5, JPR_RAID5, JPR_RAID5 };
    uint32_t sizes[] = { 2, 3, 3, 4, 5 };
    for (int i = 0; i < 5; i++) {
        test_model(levels[i], sizes[i]);
        test_degraded_and_rebuild(levels[i], sizes[i]);
        test_failure_during_operation(levels[i], sizes[i]);
        test_crash_recovery(levels[i], sizes[i]);
        test_generation_fencing(levels[i], sizes[i]);
    }
    test_array_failure();
    test_superblock_damage();
    test_scrub_repair();
    test_rebuild_failure();
    free(g_model);
    printf("blockraid_tests: %d checks passed\n", g_checks);
    return 0;
}

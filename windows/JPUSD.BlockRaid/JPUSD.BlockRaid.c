#include "JPUSD.BlockRaid.h"

#include <string.h>

#define JPR_RETRY (-100) /* internal: a member failed, state changed, retry */
#define SB_MAGIC 0x31445241554A5055ull /* "UPJUARD1" little-endian tag */
#define SB_VERSION 1u

/* ---- helpers --------------------------------------------------------- */

static uint32_t crc32_calc(const uint8_t *p, size_t n)
{
    uint32_t c = 0xFFFFFFFFu;
    for (size_t i = 0; i < n; i++) {
        c ^= p[i];
        for (int k = 0; k < 8; k++)
            c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
    }
    return ~c;
}

static void put32(uint8_t *p, uint32_t v) { for (int i = 0; i < 4; i++) p[i] = (uint8_t)(v >> (8 * i)); }
static void put64(uint8_t *p, uint64_t v) { for (int i = 0; i < 8; i++) p[i] = (uint8_t)(v >> (8 * i)); }
static uint32_t get32(const uint8_t *p) { uint32_t v = 0; for (int i = 3; i >= 0; i--) v = (v << 8) | p[i]; return v; }
static uint64_t get64(const uint8_t *p) { uint64_t v = 0; for (int i = 7; i >= 0; i--) v = (v << 8) | p[i]; return v; }

static void xor_into(uint8_t *dst, const uint8_t *src, size_t n)
{
    for (size_t i = 0; i < n; i++) dst[i] ^= src[i];
}

size_t jpr_scratch_bytes(uint32_t chunk_sectors, uint32_t sector_size)
{
    return 3u * (size_t)chunk_sectors * sector_size;
}

static size_t chunk_bytes(const jpr_array *a)
{
    return (size_t)a->cfg.chunk_sectors * a->cfg.sector_size;
}

static uint8_t *buf0(jpr_array *a) { return a->scratch; }
static uint8_t *buf1(jpr_array *a) { return a->scratch + chunk_bytes(a); }
static uint8_t *buf2(jpr_array *a) { return a->scratch + 2u * chunk_bytes(a); }

static uint32_t data_members(const jpr_array *a)
{
    return a->cfg.level == JPR_RAID5 ? a->cfg.members - 1u : 1u;
}

static uint64_t member_lba(const jpr_array *a, uint64_t row, uint32_t off)
{
    return JPR_META_SECTORS + row * a->cfg.chunk_sectors + off;
}

/* A member serves a row if it is online, or is rebuilding and already past it. */
static int usable(const jpr_array *a, uint32_t m, uint64_t row)
{
    if (a->state[m] == JPR_MEMBER_ONLINE) return 1;
    return a->state[m] == JPR_MEMBER_REBUILDING && row < a->rebuild_row;
}

static uint32_t unusable_count(const jpr_array *a, uint64_t row)
{
    uint32_t c = 0;
    for (uint32_t m = 0; m < a->cfg.members; m++)
        if (!usable(a, m, row)) c++;
    return c;
}

static uint32_t parity_member(const jpr_array *a, uint64_t row)
{
    return (a->cfg.members - 1u) - (uint32_t)(row % a->cfg.members);
}

static uint32_t data_member(const jpr_array *a, uint64_t row, uint32_t d)
{
    return (parity_member(a, row) + 1u + d) % a->cfg.members;
}

uint32_t jpr_online_members(const jpr_array *a)
{
    uint32_t c = 0;
    for (uint32_t m = 0; m < a->cfg.members; m++)
        if (a->state[m] == JPR_MEMBER_ONLINE) c++;
    return c;
}

int jpr_member_state(const jpr_array *a, uint32_t index)
{
    return index < a->cfg.members ? a->state[index] : JPR_E_PARAM;
}

static void update_failed_flag(jpr_array *a)
{
    uint32_t need = a->cfg.level == JPR_RAID5 ? a->cfg.members - 1u : 1u;
    a->array_failed = jpr_online_members(a) < need;
}

/* ---- superblocks ----------------------------------------------------- */

static void sb_encode(const jpr_array *a, uint32_t index, uint8_t *sector)
{
    memset(sector, 0, a->cfg.sector_size);
    put64(sector + 0, SB_MAGIC);
    put32(sector + 8, SB_VERSION);
    put32(sector + 12, (uint32_t)a->cfg.level);
    put32(sector + 16, a->cfg.members);
    put32(sector + 20, index);
    put32(sector + 24, a->cfg.sector_size);
    put32(sector + 28, a->cfg.chunk_sectors);
    put64(sector + 32, a->cfg.member_sectors);
    put64(sector + 40, a->generation);
    memcpy(sector + 48, a->cfg.uuid, 16);
    put32(sector + 64, crc32_calc(sector, 64));
}

static int sb_decode(const jpr_array *a, uint32_t index, const uint8_t *s, uint64_t *generation)
{
    if (get64(s) != SB_MAGIC || get32(s + 8) != SB_VERSION) return 0;
    if (get32(s + 64) != crc32_calc(s, 64)) return 0;
    if (get32(s + 12) != (uint32_t)a->cfg.level || get32(s + 16) != a->cfg.members) return 0;
    if (get32(s + 20) != index || get32(s + 24) != a->cfg.sector_size) return 0;
    if (get32(s + 28) != a->cfg.chunk_sectors || get64(s + 32) != a->cfg.member_sectors) return 0;
    if (memcmp(s + 48, a->cfg.uuid, 16) != 0) return 0;
    *generation = get64(s + 40);
    return 1;
}

static int write_sb(jpr_array *a, uint32_t m)
{
    uint8_t *s = buf2(a);
    sb_encode(a, m, s);
    for (uint64_t copy = 0; copy < 2; copy++) {
        int rc = a->cfg.io[m].write(a->cfg.io[m].ctx, copy, 1, s);
        if (rc != JPR_OK) return rc;
    }
    return a->cfg.io[m].flush(a->cfg.io[m].ctx);
}

/* Persist the current generation to every online member; members that cannot
 * take it are failed and the generation advances again. */
static int persist_sbs(jpr_array *a)
{
    int changed;
    do {
        changed = 0;
        for (uint32_t m = 0; m < a->cfg.members; m++) {
            if (a->state[m] != JPR_MEMBER_ONLINE) continue;
            int rc = write_sb(a, m);
            if (rc == JPR_E_ABORT) return rc;
            if (rc != JPR_OK) {
                a->state[m] = JPR_MEMBER_FAILED;
                a->generation++;
                changed = 1;
            }
        }
    } while (changed);
    update_failed_flag(a);
    return JPR_OK;
}

static int mark_failed(jpr_array *a, uint32_t m)
{
    if (a->state[m] == JPR_MEMBER_FAILED) return JPR_OK;
    a->state[m] = JPR_MEMBER_FAILED;
    a->generation++;
    update_failed_flag(a);
    return persist_sbs(a);
}

/* Interprets a member-callback result. Returns JPR_OK, JPR_E_ABORT, or
 * JPR_RETRY after failing the member. */
static int member_result(jpr_array *a, uint32_t m, int rc)
{
    if (rc == JPR_OK) return JPR_OK;
    if (rc == JPR_E_ABORT) return JPR_E_ABORT;
    int frc = mark_failed(a, m);
    if (frc == JPR_E_ABORT) return frc;
    return JPR_RETRY;
}

static int mread(jpr_array *a, uint32_t m, uint64_t row, uint32_t off, uint32_t n, void *buf)
{
    return member_result(a, m, a->cfg.io[m].read(a->cfg.io[m].ctx, member_lba(a, row, off), n, buf));
}

static int mwrite(jpr_array *a, uint32_t m, uint64_t row, uint32_t off, uint32_t n, const void *buf)
{
    return member_result(a, m, a->cfg.io[m].write(a->cfg.io[m].ctx, member_lba(a, row, off), n, buf));
}

/* ---- open / geometry ------------------------------------------------- */

int jpr_open(jpr_array *a, const jpr_config *cfg, uint8_t *scratch, size_t scratch_len)
{
    if (!a || !cfg || !scratch) return JPR_E_PARAM;
    if (cfg->level != JPR_RAID1 && cfg->level != JPR_RAID5) return JPR_E_PARAM;
    if (cfg->members > JPR_MAX_MEMBERS) return JPR_E_PARAM;
    if (cfg->level == JPR_RAID1 && cfg->members < 2) return JPR_E_PARAM;
    if (cfg->level == JPR_RAID5 && cfg->members < 3) return JPR_E_PARAM;
    if (cfg->sector_size != 512u && cfg->sector_size != 4096u) return JPR_E_PARAM;
    if (cfg->chunk_sectors == 0 || cfg->chunk_sectors > 2048u) return JPR_E_PARAM;
    if (cfg->member_sectors <= JPR_META_SECTORS + cfg->chunk_sectors) return JPR_E_PARAM;
    if (!cfg->intent.mark || !cfg->intent.clear || !cfg->intent.next_dirty) return JPR_E_PARAM;
    for (uint32_t m = 0; m < cfg->members; m++)
        if (!cfg->io[m].read || !cfg->io[m].write || !cfg->io[m].flush) return JPR_E_PARAM;
    if (scratch_len < jpr_scratch_bytes(cfg->chunk_sectors, cfg->sector_size)) return JPR_E_PARAM;

    memset(a, 0, sizeof(*a));
    a->cfg = *cfg;
    a->rows = (cfg->member_sectors - JPR_META_SECTORS) / cfg->chunk_sectors;
    a->scratch = scratch;
    a->scratch_len = scratch_len;
    a->generation = 1;
    for (uint32_t m = 0; m < cfg->members; m++) a->state[m] = JPR_MEMBER_FAILED;
    a->array_failed = 1;
    return JPR_OK;
}

uint64_t jpr_capacity_sectors(const jpr_array *a)
{
    return a->rows * a->cfg.chunk_sectors * data_members(a);
}

/* ---- row resync and verification ------------------------------------ */

/* Recompute redundancy of one row from the data members. Returns JPR_OK,
 * JPR_E_CORRUPT when redundancy was already lost, or another error. */
static int resync_row(jpr_array *a, uint64_t row, int *lost_redundancy)
{
    uint32_t n = a->cfg.members, cs = a->cfg.chunk_sectors;
    size_t cb = chunk_bytes(a);
    *lost_redundancy = 0;

    for (int attempt = 0; attempt <= (int)n; attempt++) {
        if (a->array_failed) return JPR_E_FAILED;
        int rc = JPR_OK;
        if (a->cfg.level == JPR_RAID1) {
            uint32_t src = n;
            for (uint32_t m = 0; m < n; m++)
                if (usable(a, m, row)) { src = m; break; }
            if (src == n) return JPR_E_FAILED;
            rc = mread(a, src, row, 0, cs, buf0(a));
            for (uint32_t m = 0; rc == JPR_OK && m < n; m++)
                if (m != src && usable(a, m, row)) rc = mwrite(a, m, row, 0, cs, buf0(a));
        } else {
            uint32_t p = parity_member(a, row);
            if (!usable(a, p, row)) return JPR_OK; /* nothing to rewrite */
            if (unusable_count(a, row) != 0) { *lost_redundancy = 1; return JPR_E_CORRUPT; }
            memset(buf0(a), 0, cb);
            for (uint32_t m = 0; rc == JPR_OK && m < n; m++) {
                if (m == p) continue;
                rc = mread(a, m, row, 0, cs, buf1(a));
                if (rc == JPR_OK) xor_into(buf0(a), buf1(a), cb);
            }
            if (rc == JPR_OK) rc = mwrite(a, p, row, 0, cs, buf0(a));
        }
        if (rc != JPR_RETRY) return rc;
    }
    return JPR_E_IO;
}

int jpr_scrub(jpr_array *a, int repair, uint64_t *mismatches)
{
    uint64_t bad = 0;
    if (!a || !mismatches) return JPR_E_PARAM;
    uint32_t n = a->cfg.members, cs = a->cfg.chunk_sectors;
    size_t cb = chunk_bytes(a);
    *mismatches = 0;
    if (a->array_failed || jpr_online_members(a) != n) return JPR_E_STATE;
    if (jpr_flush(a) != JPR_OK) return JPR_E_IO;

    for (uint64_t row = 0; row < a->rows; row++) {
        int ok = 1, rc = JPR_OK;
        if (a->cfg.level == JPR_RAID1) {
            rc = mread(a, 0, row, 0, cs, buf0(a));
            for (uint32_t m = 1; rc == JPR_OK && m < n; m++) {
                rc = mread(a, m, row, 0, cs, buf1(a));
                if (rc == JPR_OK && memcmp(buf0(a), buf1(a), cb) != 0) ok = 0;
            }
        } else {
            memset(buf0(a), 0, cb);
            for (uint32_t m = 0; rc == JPR_OK && m < n; m++) {
                rc = mread(a, m, row, 0, cs, buf1(a));
                if (rc == JPR_OK) xor_into(buf0(a), buf1(a), cb);
            }
            for (size_t i = 0; rc == JPR_OK && i < cb; i++)
                if (buf0(a)[i]) { ok = 0; break; }
        }
        if (rc == JPR_E_ABORT) return rc;
        if (rc != JPR_OK) return JPR_E_IO;
        if (!ok) {
            bad++;
            if (repair) {
                int lost;
                rc = resync_row(a, row, &lost);
                if (rc != JPR_OK) return rc;
            }
        }
    }
    *mismatches = bad;
    return repair ? jpr_flush(a) : JPR_OK;
}

/* ---- intent handling ------------------------------------------------- */

static int in_pending(const jpr_array *a, uint64_t row)
{
    for (uint32_t i = 0; i < a->pending_count; i++)
        if (a->pending[i] == row) return 1;
    return 0;
}

static void forget_pending(jpr_array *a, uint64_t row)
{
    for (uint32_t i = 0; i < a->pending_count; i++)
        if (a->pending[i] == row) {
            a->pending[i] = a->pending[--a->pending_count];
            return;
        }
}

int jpr_flush(jpr_array *a)
{
    int result = JPR_OK;
    if (a->array_failed) return JPR_E_FAILED;
    for (uint32_t m = 0; m < a->cfg.members; m++) {
        if (a->state[m] == JPR_MEMBER_FAILED) continue;
        int rc = a->cfg.io[m].flush(a->cfg.io[m].ctx);
        if (rc == JPR_E_ABORT) return rc;
        if (rc != JPR_OK) {
            int frc = mark_failed(a, m);
            if (frc == JPR_E_ABORT) return frc;
        }
    }
    if (a->array_failed) return JPR_E_FAILED;
    while (a->pending_count) {
        uint64_t row = a->pending[a->pending_count - 1u];
        int rc = a->cfg.intent.clear(a->cfg.intent.ctx, row);
        if (rc == JPR_E_ABORT) return rc;
        if (rc != JPR_OK) { result = JPR_E_IO; break; }
        a->pending_count--;
    }
    return result;
}

static int ensure_dirty(jpr_array *a, uint64_t row)
{
    if (in_pending(a, row)) return JPR_OK;
    if (a->pending_count == JPR_PENDING_ROWS) {
        int rc = jpr_flush(a);
        if (rc != JPR_OK) return rc;
    }
    int rc = a->cfg.intent.mark(a->cfg.intent.ctx, row);
    if (rc != JPR_OK) return rc == JPR_E_ABORT ? rc : JPR_E_IO;
    a->pending[a->pending_count++] = row;
    return JPR_OK;
}

/* ---- piece operations (never cross a chunk boundary) ----------------- */

static int raid5_xor_others(jpr_array *a, uint64_t row, uint32_t off, uint32_t n,
                            uint32_t skip, uint8_t *out)
{
    size_t bytes = (size_t)n * a->cfg.sector_size;
    memset(out, 0, bytes);
    for (uint32_t m = 0; m < a->cfg.members; m++) {
        if (m == skip) continue;
        if (!usable(a, m, row)) return JPR_E_FAILED;
        int rc = mread(a, m, row, off, n, buf2(a));
        if (rc != JPR_OK) return rc;
        xor_into(out, buf2(a), bytes);
    }
    return JPR_OK;
}

static int piece_read(jpr_array *a, uint64_t row, uint32_t d, uint32_t off, uint32_t n, uint8_t *out)
{
    if (a->cfg.level == JPR_RAID1) {
        for (uint32_t m = 0; m < a->cfg.members; m++) {
            if (!usable(a, m, row)) continue;
            return mread(a, m, row, off, n, out);
        }
        return JPR_E_FAILED;
    }
    if (unusable_count(a, row) > 1) return JPR_E_FAILED;
    uint32_t m = data_member(a, row, d);
    if (usable(a, m, row)) return mread(a, m, row, off, n, out);
    return raid5_xor_others(a, row, off, n, m, out);
}

static int piece_write(jpr_array *a, uint64_t row, uint32_t d, uint32_t off, uint32_t n, const uint8_t *in)
{
    size_t bytes = (size_t)n * a->cfg.sector_size;
    int rc;

    if (a->cfg.level == JPR_RAID1) {
        uint32_t wrote = 0;
        if (unusable_count(a, row) == a->cfg.members) return JPR_E_FAILED;
        rc = ensure_dirty(a, row);
        if (rc != JPR_OK) return rc;
        for (uint32_t m = 0; m < a->cfg.members; m++) {
            if (!usable(a, m, row)) continue;
            rc = mwrite(a, m, row, off, n, in);
            if (rc == JPR_E_ABORT) return rc;
            if (rc == JPR_OK) wrote++;
        }
        return wrote ? JPR_OK : JPR_E_FAILED;
    }

    if (unusable_count(a, row) > 1) return JPR_E_FAILED;
    uint32_t p = parity_member(a, row), m = data_member(a, row, d);
    rc = ensure_dirty(a, row);
    if (rc != JPR_OK) return rc;

    if (usable(a, m, row) && usable(a, p, row)) {
        rc = mread(a, m, row, off, n, buf0(a));
        if (rc != JPR_OK) return rc;
        rc = mread(a, p, row, off, n, buf1(a));
        if (rc != JPR_OK) return rc;
        xor_into(buf1(a), buf0(a), bytes);
        xor_into(buf1(a), in, bytes);
        rc = mwrite(a, p, row, off, n, buf1(a)); /* parity first: see docs */
        if (rc != JPR_OK) return rc;
        return mwrite(a, m, row, off, n, in);
    }
    if (usable(a, m, row)) /* parity member lost: data only */
        return mwrite(a, m, row, off, n, in);

    /* data member lost: fold the new data into the XOR of surviving data */
    memset(buf0(a), 0, bytes);
    for (uint32_t k = 0; k < a->cfg.members; k++) {
        if (k == p || k == m) continue;
        rc = mread(a, k, row, off, n, buf1(a));
        if (rc != JPR_OK) return rc;
        xor_into(buf0(a), buf1(a), bytes);
    }
    xor_into(buf0(a), in, bytes);
    return mwrite(a, p, row, off, n, buf0(a));
}

/* ---- public I/O ------------------------------------------------------ */

static int range_ok(const jpr_array *a, uint64_t lba, uint32_t sectors)
{
    uint64_t cap = jpr_capacity_sectors(a);
    return sectors != 0 && lba < cap && sectors <= cap - lba;
}

static int run_pieces(jpr_array *a, uint64_t lba, uint32_t sectors, uint8_t *buf, int is_write)
{
    uint32_t cs = a->cfg.chunk_sectors, dm = data_members(a);
    while (sectors) {
        uint64_t gc = lba / cs;
        uint32_t off = (uint32_t)(lba % cs);
        uint32_t n = cs - off < sectors ? cs - off : sectors;
        uint64_t row = a->cfg.level == JPR_RAID5 ? gc / dm : gc;
        uint32_t d = a->cfg.level == JPR_RAID5 ? (uint32_t)(gc % dm) : 0u;
        int rc = JPR_RETRY;
        for (uint32_t attempt = 0; rc == JPR_RETRY && attempt <= a->cfg.members; attempt++) {
            if (a->array_failed) return JPR_E_FAILED;
            rc = is_write ? piece_write(a, row, d, off, n, buf)
                          : piece_read(a, row, d, off, n, buf);
        }
        if (rc == JPR_RETRY) rc = JPR_E_IO;
        if (rc != JPR_OK) {
            if (rc != JPR_E_ABORT && is_write) forget_pending(a, row); /* stays dirty on disk */
            return rc;
        }
        lba += n; sectors -= n; buf += (size_t)n * a->cfg.sector_size;
    }
    return JPR_OK;
}

int jpr_read(jpr_array *a, uint64_t lba, uint32_t sectors, void *buf)
{
    if (!a || !buf) return JPR_E_PARAM;
    if (a->array_failed) return JPR_E_FAILED;
    if (!range_ok(a, lba, sectors)) return JPR_E_RANGE;
    return run_pieces(a, lba, sectors, (uint8_t *)buf, 0);
}

int jpr_write(jpr_array *a, uint64_t lba, uint32_t sectors, const void *buf)
{
    if (!a || !buf) return JPR_E_PARAM;
    if (a->array_failed) return JPR_E_FAILED;
    if (!range_ok(a, lba, sectors)) return JPR_E_RANGE;
    return run_pieces(a, lba, sectors, (uint8_t *)(uintptr_t)buf, 1);
}

/* ---- format / assemble / recover ------------------------------------ */

int jpr_format(jpr_array *a)
{
    if (!a) return JPR_E_PARAM;
    for (uint32_t m = 0; m < a->cfg.members; m++) a->state[m] = JPR_MEMBER_ONLINE;
    a->generation = 1;
    a->array_failed = 0;
    a->pending_count = 0;
    for (uint32_t m = 0; m < a->cfg.members; m++) {
        int rc = write_sb(a, m);
        if (rc != JPR_OK) { a->array_failed = 1; return rc == JPR_E_ABORT ? rc : JPR_E_IO; }
    }
    for (uint64_t row = 0; row < a->rows; row++) {
        int lost, rc = resync_row(a, row, &lost);
        if (rc != JPR_OK) return rc;
    }
    return jpr_flush(a);
}

int jpr_assemble(jpr_array *a)
{
    uint64_t gen[JPR_MAX_MEMBERS] = {0};
    int valid[JPR_MAX_MEMBERS] = {0};
    uint64_t best = 0;
    if (!a) return JPR_E_PARAM;
    a->pending_count = 0;
    for (uint32_t m = 0; m < a->cfg.members; m++) {
        for (uint64_t copy = 0; copy < 2 && !valid[m]; copy++) {
            int rc = a->cfg.io[m].read(a->cfg.io[m].ctx, copy, 1, buf2(a));
            if (rc == JPR_E_ABORT) return rc;
            if (rc == JPR_OK && sb_decode(a, m, buf2(a), &gen[m])) valid[m] = 1;
        }
        if (valid[m] && gen[m] > best) best = gen[m];
    }
    for (uint32_t m = 0; m < a->cfg.members; m++)
        a->state[m] = (valid[m] && gen[m] == best) ? JPR_MEMBER_ONLINE : JPR_MEMBER_FAILED;
    a->generation = best ? best : 1;
    update_failed_flag(a);
    return a->array_failed ? JPR_E_FAILED : JPR_OK;
}

int jpr_recover(jpr_array *a, uint64_t *unrecoverable)
{
    uint64_t from = 0, row, lost_rows = 0;
    if (!a || !unrecoverable) return JPR_E_PARAM;
    *unrecoverable = 0;
    if (a->array_failed) return JPR_E_FAILED;
    while (a->cfg.intent.next_dirty(a->cfg.intent.ctx, from, &row)) {
        int lost, rc = resync_row(a, row, &lost);
        if (rc == JPR_E_ABORT) return rc;
        if (lost) lost_rows++;
        else if (rc != JPR_OK) return rc;
        rc = a->cfg.intent.clear(a->cfg.intent.ctx, row);
        if (rc != JPR_OK) return rc == JPR_E_ABORT ? rc : JPR_E_IO;
        from = row + 1u;
    }
    *unrecoverable = lost_rows;
    return jpr_flush(a);
}

/* ---- replacement and rebuild ---------------------------------------- */

int jpr_replace_member(jpr_array *a, uint32_t index, const jpr_member_io *io)
{
    if (!a || !io || index >= a->cfg.members) return JPR_E_PARAM;
    if (!io->read || !io->write || !io->flush) return JPR_E_PARAM;
    if (a->state[index] != JPR_MEMBER_FAILED) return JPR_E_STATE;
    a->cfg.io[index] = *io;
    return JPR_OK;
}

int jpr_rebuild(jpr_array *a, uint32_t index)
{
    if (!a || index >= a->cfg.members) return JPR_E_PARAM;
    uint32_t n = a->cfg.members, cs = a->cfg.chunk_sectors;
    size_t cb = chunk_bytes(a);
    if (a->state[index] != JPR_MEMBER_FAILED || a->array_failed) return JPR_E_STATE;
    if (jpr_flush(a) != JPR_OK) return JPR_E_IO;
    if (a->pending_count) return JPR_E_STATE;

    a->state[index] = JPR_MEMBER_REBUILDING;
    a->rebuild_row = 0;
    for (uint64_t row = 0; row < a->rows; row++) {
        int rc = JPR_OK;
        if (a->cfg.level == JPR_RAID1) {
            uint32_t src = n;
            for (uint32_t m = 0; m < n; m++)
                if (m != index && usable(a, m, row)) { src = m; break; }
            if (src == n) { rc = JPR_E_FAILED; }
            else rc = mread(a, src, row, 0, cs, buf0(a));
        } else {
            memset(buf0(a), 0, cb);
            for (uint32_t m = 0; rc == JPR_OK && m < n; m++) {
                if (m == index) continue;
                if (!usable(a, m, row)) { rc = JPR_E_FAILED; break; }
                rc = mread(a, m, row, 0, cs, buf1(a));
                if (rc == JPR_OK) xor_into(buf0(a), buf1(a), cb);
            }
        }
        if (rc == JPR_OK) {
            rc = a->cfg.io[index].write(a->cfg.io[index].ctx, member_lba(a, row, 0), cs, buf0(a));
            if (rc != JPR_OK && rc != JPR_E_ABORT) rc = JPR_E_IO;
        }
        if (rc != JPR_OK) {
            if (rc == JPR_E_ABORT) return rc;
            a->state[index] = JPR_MEMBER_FAILED;
            update_failed_flag(a);
            return rc == JPR_RETRY ? JPR_E_IO : rc;
        }
        a->rebuild_row = row + 1u;
    }
    int rc = a->cfg.io[index].flush(a->cfg.io[index].ctx);
    if (rc != JPR_OK) {
        a->state[index] = JPR_MEMBER_FAILED;
        update_failed_flag(a);
        return rc == JPR_E_ABORT ? rc : JPR_E_IO;
    }
    a->state[index] = JPR_MEMBER_ONLINE;
    a->generation++;
    update_failed_flag(a);
    return persist_sbs(a);
}

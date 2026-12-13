/*
 * JP-USD block RAID core (RAID-1 mirror, RAID-5 rotating parity).
 *
 * Portable C11, no allocation, no OS calls: the caller supplies member I/O
 * callbacks, a durable write-intent store and one scratch buffer. The same
 * source is host-tested here and is linkable from a user-mode service or a
 * kernel component. It is NOT validated on physical devices or under power
 * loss; see docs/BLOCK_RAID.md for the exact guarantees and limits.
 *
 * Concurrency: one array object must be driven by one thread at a time.
 * The caller serialises jpr_read/jpr_write/jpr_flush/jpr_recover/jpr_scrub/
 * jpr_rebuild.
 */
#ifndef JPUSD_BLOCKRAID_H
#define JPUSD_BLOCKRAID_H

#include <stddef.h>
#include <stdint.h>

#define JPR_MAX_MEMBERS 16u
#define JPR_META_SECTORS 8u      /* reserved at the start of every member */
#define JPR_PENDING_ROWS 64u     /* dirty rows awaiting flush before clear */

enum jpr_level { JPR_RAID1 = 1, JPR_RAID5 = 5 };
enum jpr_state { JPR_MEMBER_ONLINE = 0, JPR_MEMBER_FAILED = 1, JPR_MEMBER_REBUILDING = 2 };

/* Return codes. Member callbacks may return JPR_OK, JPR_E_IO or JPR_E_ABORT. */
enum {
    JPR_OK = 0,
    JPR_E_IO = -1,       /* member device error: the member is failed */
    JPR_E_ABORT = -2,    /* host/power loss: stop at once, change no state */
    JPR_E_RANGE = -3,
    JPR_E_FAILED = -4,   /* more members lost than the level tolerates */
    JPR_E_PARAM = -5,
    JPR_E_CORRUPT = -6,
    JPR_E_STATE = -7
};

typedef struct jpr_member_io {
    int (*read)(void *ctx, uint64_t lba, uint32_t sectors, void *buf);
    int (*write)(void *ctx, uint64_t lba, uint32_t sectors, const void *buf);
    int (*flush)(void *ctx);
    void *ctx;
} jpr_member_io;

/* Durable write-intent store. mark() must be durable before it returns. */
typedef struct jpr_intent_ops {
    int (*mark)(void *ctx, uint64_t row);
    int (*clear)(void *ctx, uint64_t row);
    /* Find the first dirty row >= from. Return 1 and set *row, or 0 if none. */
    int (*next_dirty)(void *ctx, uint64_t from, uint64_t *row);
    void *ctx;
} jpr_intent_ops;

typedef struct jpr_config {
    int level;
    uint32_t members;
    uint32_t sector_size;      /* 512 or 4096; identical on every member */
    uint32_t chunk_sectors;    /* sectors per chunk per member */
    uint64_t member_sectors;   /* total sectors per member, metadata included */
    uint8_t uuid[16];
    jpr_member_io io[JPR_MAX_MEMBERS];
    jpr_intent_ops intent;
} jpr_config;

typedef struct jpr_array {
    jpr_config cfg;
    uint64_t rows;
    uint64_t generation;
    uint64_t rebuild_row;
    uint8_t state[JPR_MAX_MEMBERS];
    int array_failed;
    uint8_t *scratch;
    size_t scratch_len;
    uint64_t pending[JPR_PENDING_ROWS];
    uint32_t pending_count;
} jpr_array;

size_t jpr_scratch_bytes(uint32_t chunk_sectors, uint32_t sector_size);

/* Validates the configuration. Performs no I/O. */
int jpr_open(jpr_array *a, const jpr_config *cfg, uint8_t *scratch, size_t scratch_len);
/* Writes fresh superblocks and performs the initial parity/mirror resync. */
int jpr_format(jpr_array *a);
/* Reads superblocks, fences stale or foreign members, leaves the array online
 * if enough members remain. Call jpr_recover() before accepting I/O. */
int jpr_assemble(jpr_array *a);
/* Resynchronises every dirty row. *unrecoverable counts rows whose redundancy
 * was already lost when the crash happened (write hole while degraded). */
int jpr_recover(jpr_array *a, uint64_t *unrecoverable);

uint64_t jpr_capacity_sectors(const jpr_array *a);
int jpr_read(jpr_array *a, uint64_t lba, uint32_t sectors, void *buf);
int jpr_write(jpr_array *a, uint64_t lba, uint32_t sectors, const void *buf);
/* Makes all prior writes durable on every member, then clears write intents. */
int jpr_flush(jpr_array *a);

/* Verifies (and optionally repairs) redundancy. Requires a fully online array. */
int jpr_scrub(jpr_array *a, int repair, uint64_t *mismatches);
/* Installs a replacement device for a failed member and rebuilds it. */
int jpr_replace_member(jpr_array *a, uint32_t index, const jpr_member_io *io);
int jpr_rebuild(jpr_array *a, uint32_t index);

uint32_t jpr_online_members(const jpr_array *a);
int jpr_member_state(const jpr_array *a, uint32_t index);

#endif

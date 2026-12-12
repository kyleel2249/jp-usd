"""Persistent file-backed block-extent pool reference backend.

This module exercises virtual-LBA mapping and block I/O semantics against regular
backing files. It is NOT a physical-disk allocator, kernel driver, or production
Storport backend. Physical members must never be passed here as raw device paths.
A write is durable and crash-atomic: one that spans several extents is recorded in
a pool-level redo journal first, and a part-finished write is completed from that
journal before any overlapping I/O. The caller of a failed write must treat its
range as indeterminate until a read succeeds. Pools are spanned only: there is no
redundancy, so losing a member loses the data on it.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable

from .block_backend import BlockDeviceError, DurableFileBlockDevice
from .filelock import ProcessLock


class BlockPoolError(RuntimeError):
    pass


class MemberOffline(BlockPoolError):
    pass


class ExtentBlockPool:
    """Persistent linear block address space over independent backing files.

    Member files model reserved extents and make the mapping engine testable
    without destructive raw-device access. Extents are allocated in order and
    remain bound to their member until a separately validated evacuation exists.
    """

    SCHEMA_VERSION = 1

    def __init__(self, metadata_root: str | os.PathLike[str], *, extent_bytes: int = 4 * 1024 * 1024,
                 journal_retention: int = 10_000):
        if journal_retention < 1:
            raise ValueError("journal_retention must be at least 1")
        self.journal_retention = journal_retention
        if extent_bytes <= 0 or extent_bytes % 512:
            raise ValueError("extent_bytes must be a positive multiple of 512")
        self.root = Path(metadata_root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "block-pool.sqlite3"
        self.extent_bytes = extent_bytes
        self.write_journal = self.root / "pool-write.journal"
        self._lock = ProcessLock(self.root / "block-pool.lock")
        self._devices: dict[str, DurableFileBlockDevice] = {}
        with self._lock:
            self._initialize()
            try:
                self._replay()
            except (BlockPoolError, BlockDeviceError):
                pass  # stays pending so check() works; affected I/O keeps failing closed

    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def _db(self):
        db = self._connect()
        try:
            yield db
        finally:
            db.close()

    def _initialize(self):
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS metadata(
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS members(
                    member_id TEXT PRIMARY KEY,
                    path TEXT NOT NULL UNIQUE,
                    capacity_bytes INTEGER NOT NULL,
                    sector_size INTEGER NOT NULL,
                    next_offset INTEGER NOT NULL DEFAULT 0,
                    online INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS extents(
                    extent_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    logical_start INTEGER NOT NULL UNIQUE,
                    length INTEGER NOT NULL,
                    member_id TEXT NOT NULL REFERENCES members(member_id),
                    member_offset INTEGER NOT NULL,
                    state TEXT NOT NULL DEFAULT 'ACTIVE'
                );
                CREATE TABLE IF NOT EXISTS io_journal(
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    operation TEXT NOT NULL,
                    logical_offset INTEGER NOT NULL,
                    byte_length INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    created_utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS free_extents(
                    member_id TEXT NOT NULL REFERENCES members(member_id) ON DELETE CASCADE,
                    member_offset INTEGER NOT NULL,
                    length INTEGER NOT NULL,
                    PRIMARY KEY(member_id,member_offset)
                );
            """)
            row = db.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
            if row is None:
                db.execute("INSERT INTO metadata(key,value) VALUES('schema_version',?)",
                           (str(self.SCHEMA_VERSION),))
            elif int(row["value"]) != self.SCHEMA_VERSION:
                raise BlockPoolError("Unsupported block-pool metadata schema version.")
            db.execute("INSERT OR IGNORE INTO metadata(key,value) VALUES('pool_id',?)", (str(uuid.uuid4()),))
            self.pool_id = db.execute("SELECT value FROM metadata WHERE key='pool_id'").fetchone()["value"]

    @staticmethod
    def create_member_image(path: str | os.PathLike[str], capacity_bytes: int) -> Path:
        """Create a sparse regular-file test member; never opens a physical device."""
        target = Path(path).resolve()
        if capacity_bytes <= 0 or capacity_bytes % 512:
            raise ValueError("capacity_bytes must be a positive multiple of 512")
        target.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        try:
            os.ftruncate(fd, capacity_bytes)
            os.fsync(fd)
        except Exception:
            os.close(fd)
            target.unlink(missing_ok=True)
            raise
        else:
            os.close(fd)
        return target

    def add_member(self, member_id: str, backing_file: str | os.PathLike[str],
                   *, sector_size: int = 512) -> dict:
        """Register an existing regular backing file without resizing or formatting it."""
        if not member_id or not member_id.strip():
            raise ValueError("member_id is required")
        if sector_size not in (512, 4096):
            raise ValueError("sector_size must be 512 or 4096")
        # Reject Windows device namespaces before pathlib attempts resolution.
        # Resolving \\\\.\\PhysicalDriveN can raise platform-specific OSError
        # (or probe the device) instead of the stable reference-backend error.
        raw_path = os.fspath(backing_file)
        if isinstance(raw_path, bytes):
            raw_path = os.fsdecode(raw_path)
        slash = chr(92)
        normalized = raw_path.replace("/", slash).casefold()
        device_namespace = slash * 2 + "." + slash
        globalroot_namespace = slash * 2 + "?" + slash + "globalroot" + slash + "device" + slash
        nt_device_namespace = slash + "device" + slash + "harddisk"
        if (normalized.startswith(device_namespace) or
                normalized.startswith(globalroot_namespace) or
                normalized.startswith(nt_device_namespace)):
            raise BlockPoolError(
                "Physical device paths are not accepted by the regular-file reference backend."
            )
        path = Path(backing_file).resolve(strict=True)
        if not path.is_file():
            raise BlockPoolError("Only regular backing files are accepted by this reference backend.")
        if self.root == path or self.root in path.parents:
            raise BlockPoolError("Backing files cannot be inside the metadata directory.")
        size = path.stat().st_size
        if size <= 0 or size % sector_size:
            raise BlockPoolError("Backing file size must be positive and sector aligned.")
        if size % self.extent_bytes or self.extent_bytes % sector_size:
            raise BlockPoolError("Backing capacity and extent size must align to the member sector size.")
        with self._lock:
            for member in self.members():
                if os.path.exists(member["path"]) and os.path.samefile(member["path"], path):
                    raise BlockPoolError(f"That file is already registered as member {member['member_id']}.")
            fixed = self._fixed_sector_size()
            if fixed is not None and sector_size > fixed:
                raise BlockPoolError(
                    f"The virtual disk already uses {fixed}-byte sectors; a {sector_size}-byte "
                    "member would change its geometry."
                )
            # New capacity must read as zeros, so a member may not bring old data.
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1 << 20), b""):
                    if block.count(0) != len(block):
                        raise BlockPoolError("Refusing a member that already contains data.")
            claimed = self._claim(path)
            try:
                device = DurableFileBlockDevice(path, size, sector_size)
                with self._db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute(
                        "INSERT INTO members(member_id,path,capacity_bytes,sector_size,next_offset,online) "
                        "VALUES(?,?,?,?,0,1)",
                        (member_id, str(path), size, sector_size),
                    )
                    db.commit()
            except BaseException:
                if claimed:
                    self._claim_path(path).unlink(missing_ok=True)
                raise
            self._devices[member_id] = device
        return {"member_id": member_id, "capacity_bytes": size, "sector_size": sector_size,
                "backend": "regular-file-reference"}

    def members(self) -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT * FROM members ORDER BY member_id").fetchall()
        return [dict(row) for row in rows]

    def allocate(self, *, max_bytes: int | None = None) -> dict:
        """Append available aligned extents into one virtual LBA space."""
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            logical = db.execute(
                "SELECT COALESCE(MAX(logical_start + length),0) AS end FROM extents WHERE state='ACTIVE'"
            ).fetchone()["end"]
            logical_sector = self._logical_sector_size()
            # Use the largest member sector as the virtual device's alignment.
            # The previous 2**63-1 sentinel was not sector aligned and caused
            # every default allocation to fail before creating its first extent.
            if max_bytes is None:
                remaining = ((2**63 - 1) // logical_sector) * logical_sector
            else:
                if isinstance(max_bytes, bool) or not isinstance(max_bytes, int):
                    raise ValueError("max_bytes must be a positive integer")
                remaining = max_bytes
            if remaining <= 0 or remaining % logical_sector:
                raise ValueError(
                    f"max_bytes must be positive and aligned to {logical_sector} bytes"
                )
            added = 0
            created = []
            members = db.execute(
                "SELECT * FROM members WHERE online=1 ORDER BY member_id").fetchall()
            for member in members:
                if not Path(member["path"]).is_file():
                    continue
                # Reuse verified, evacuated ranges before extending the member's
                # append-only high-water mark.
                free_rows = db.execute(
                    "SELECT member_offset,length FROM free_extents WHERE member_id=? ORDER BY member_offset",
                    (member["member_id"],)
                ).fetchall()
                for free_row in free_rows:
                    free_offset, free_length = free_row["member_offset"], free_row["length"]
                    while free_length >= self.extent_bytes and remaining >= self.extent_bytes:
                        length = self.extent_bytes
                        self._scrub(member["member_id"], free_offset, length)
                        db.execute(
                            "INSERT INTO extents(logical_start,length,member_id,member_offset,state) "
                            "VALUES(?,?,?,?, 'ACTIVE')",
                            (logical, length, member["member_id"], free_offset),
                        )
                        created.append({"logical_start": logical, "length": length,
                                        "member_id": member["member_id"],
                                        "member_offset": free_offset})
                        free_offset += length
                        free_length -= length
                        logical += length
                        added += length
                        remaining -= length
                    db.execute("DELETE FROM free_extents WHERE member_id=? AND member_offset=?",
                               (member["member_id"], free_row["member_offset"]))
                    if free_length:
                        db.execute("INSERT INTO free_extents(member_id,member_offset,length) VALUES(?,?,?)",
                                   (member["member_id"], free_offset, free_length))
                free = member["capacity_bytes"] - member["next_offset"]
                offset = member["next_offset"]
                while free >= self.extent_bytes and remaining >= self.extent_bytes:
                    length = self.extent_bytes
                    self._scrub(member["member_id"], offset, length)
                    db.execute(
                        "INSERT INTO extents(logical_start,length,member_id,member_offset,state) "
                        "VALUES(?,?,?,?, 'ACTIVE')",
                        (logical, length, member["member_id"], offset),
                    )
                    db.execute("UPDATE members SET next_offset=next_offset+? WHERE member_id=?",
                               (length, member["member_id"]))
                    created.append({"logical_start": logical, "length": length,
                                    "member_id": member["member_id"],
                                    "member_offset": offset})
                    offset += length
                    logical += length
                    added += length
                    free -= length
                    remaining -= length
            if added:
                db.execute("INSERT OR IGNORE INTO metadata(key,value) VALUES('logical_sector_size',?)",
                           (str(logical_sector),))
            db.commit()
        return {"allocated_bytes": added, "virtual_capacity_bytes": logical, "extents": created}

    def capacity(self) -> dict:
        with self._db() as db:
            total = db.execute("SELECT COALESCE(SUM(length),0) AS n FROM extents WHERE state='ACTIVE'").fetchone()["n"]
            count = db.execute("SELECT COUNT(*) AS n FROM extents WHERE state='ACTIVE'").fetchone()["n"]
        with self._db() as db:
            ranges = [r["length"] for r in db.execute(
                "SELECT f.length FROM free_extents f JOIN members m ON m.member_id=f.member_id "
                "WHERE m.online=1").fetchall()]
            ranges += [r["n"] for r in db.execute(
                "SELECT capacity_bytes-next_offset AS n FROM members WHERE online=1").fetchall()]
        return {"capacity_bytes": total, "extent_count": count, "free_bytes": sum(ranges),
                "largest_free_range_bytes": max(ranges, default=0), "redundancy": "none",
                "fault_tolerance": "none"}

    def _segments(self, offset: int, length: int) -> Iterable[tuple[sqlite3.Row, int, int]]:
        end = offset + length
        cursor = offset
        with self._db() as db:
            while cursor < end:
                extent = db.execute(
                    "SELECT e.*,m.path,m.online,m.sector_size FROM extents e "
                    "JOIN members m ON m.member_id=e.member_id "
                    "WHERE e.state='ACTIVE' AND e.logical_start<=? "
                    "AND e.logical_start+e.length>? ORDER BY e.logical_start LIMIT 1",
                    (cursor, cursor),
                ).fetchone()
                if extent is None:
                    raise BlockPoolError(f"Unmapped virtual byte offset {cursor}.")
                if not extent["online"]:
                    raise MemberOffline(f"Member {extent['member_id']} is offline.")
                within = cursor - extent["logical_start"]
                take = min(end - cursor, extent["length"] - within)
                yield extent, extent["member_offset"] + within, take
                cursor += take

    def _device_for(self, member_id: str) -> DurableFileBlockDevice:
        cached = self._devices.get(member_id)
        if cached is not None:
            if not cached.path.is_file():
                raise MemberOffline(f"Backing member {member_id} is missing; refusing to recreate it.")
            return cached
        with self._db() as db:
            member = db.execute("SELECT path,capacity_bytes,sector_size FROM members WHERE member_id=?",
                                (member_id,)).fetchone()
        if member is None:
            raise KeyError(member_id)
        backing_path = Path(member["path"])
        if not backing_path.is_file():
            raise MemberOffline(f"Backing member {member_id} is missing; refusing to recreate it.")
        device = DurableFileBlockDevice(backing_path, member["capacity_bytes"], member["sector_size"])
        self._devices[member_id] = device
        return device

    def _fixed_sector_size(self) -> int | None:
        with self._db() as db:
            row = db.execute("SELECT value FROM metadata WHERE key='logical_sector_size'").fetchone()
            if row is None and db.execute("SELECT 1 FROM extents LIMIT 1").fetchone():
                # Pools created before this key existed: pin the size they use now.
                row = db.execute("SELECT MAX(sector_size) AS value FROM members").fetchone()
                db.execute("INSERT OR IGNORE INTO metadata(key,value) VALUES('logical_sector_size',?)",
                           (str(row["value"]),))
        return int(row["value"]) if row else None

    def _logical_sector_size(self) -> int:
        fixed = self._fixed_sector_size()
        if fixed is not None:
            return fixed
        with self._db() as db:
            row = db.execute("SELECT COALESCE(MAX(sector_size),512) AS n FROM members").fetchone()
        return int(row["n"])

    def _validate_io(self, offset: int, length: int):
        sector = self._logical_sector_size()
        if offset < 0 or length < 0 or offset % sector or length % sector:
            raise ValueError(f"I/O offset and length must be non-negative and {sector}-byte aligned")
        if length == 0:
            return
        with self._db() as db:
            cap = db.execute("SELECT COALESCE(SUM(length),0) AS n FROM extents "
                             "WHERE state='ACTIVE'").fetchone()["n"]
        if offset + length > cap:
            raise BlockPoolError("I/O exceeds the current virtual capacity.")

    def read(self, offset: int, length: int) -> bytes:
        self._validate_io(offset, length)
        chunks = []
        with self._lock:
            try:
                self._replay()
            except MemberOffline:
                start, end = self._pending_range()
                if offset < end and start < offset + length:
                    raise
            for extent, physical, count in self._segments(offset, length):
                data = self._device_for(extent["member_id"]).read(physical, count)
                if len(data) != count:
                    raise BlockPoolError("Short read from backing member.")
                chunks.append(data)
            result = b"".join(chunks)
            self._record("READ", offset, length, "COMPLETED")
            return result

    def write(self, offset: int, data: bytes) -> None:
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("data must be bytes-like")
        payload = memoryview(data)
        self._validate_io(offset, len(payload))
        with self._lock:
            self._replay()
            # Resolve every segment and device first, so an offline or missing
            # member is reported before any byte has been written.
            targets = [(self._device_for(extent["member_id"]), physical, count)
                       for extent, physical, count in self._segments(offset, len(payload))]
            # One segment is already atomic through the member's own WAL.
            if len(targets) > 1:
                self._journal(offset, bytes(payload))
            self._apply(targets, payload)
            self._drop_journal()
            self._record("WRITE", offset, len(payload), "DURABLE")

    def flush(self) -> None:
        """Flush every online member; success means each backing file fsync completed."""
        with self._lock:
            self._replay()
            for member in self.members():
                if not member["online"]:
                    raise MemberOffline(f"Member {member['member_id']} is offline.")
                self._device_for(member["member_id"]).flush()
            self._record("FLUSH", 0, 0, "DURABLE")

    def set_member_online(self, member_id: str, online: bool) -> None:
        with self._lock, self._db() as db:
            cursor = db.execute("UPDATE members SET online=? WHERE member_id=?",
                                (1 if online else 0, member_id))
            if cursor.rowcount != 1:
                raise KeyError(member_id)

    def evacuate_member(self, member_id: str) -> dict:
        """Copy, flush, read-back verify, then atomically remap each live extent.

        The source mapping remains authoritative until destination bytes match
        the source SHA-256. The mapping change and source-range release commit in
        one SQLite transaction. A failed copy rolls back destination allocation.
        """
        moved = 0
        with self._lock:
            self._replay()
            members = {m["member_id"]: m for m in self.members()}
            if member_id not in members:
                raise KeyError(member_id)
            if not members[member_id]["online"]:
                raise MemberOffline(f"Member {member_id} is offline; it cannot be evacuated.")
            mine = [e for e in self.mapping() if e["member_id"] == member_id]
            free_elsewhere = 0
            for m in members.values():
                if m["online"] and m["member_id"] != member_id and Path(m["path"]).is_file():
                    free_elsewhere += m["capacity_bytes"] - m["next_offset"]
                    with self._db() as db:
                        row = db.execute("SELECT COALESCE(SUM(length),0) AS n FROM free_extents WHERE member_id=?",
                                         (m["member_id"],)).fetchone()
                        free_elsewhere += int(row["n"])
            if free_elsewhere < sum(e["length"] for e in mine):
                raise BlockPoolError("Not enough free space on other members to evacuate.")
            source = self._device_for(member_id)
            for extent in mine:
                payload = source.read(extent["member_offset"], extent["length"])
                if len(payload) != extent["length"]:
                    raise BlockPoolError("Short read while evacuating source extent.")
                digest = hashlib.sha256(payload).digest()
                committed = False
                with self._db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    candidates = db.execute(
                        "SELECT * FROM members WHERE online=1 AND member_id<>? ORDER BY member_id",
                        (member_id,)
                    ).fetchall()
                    candidates = [c for c in candidates if Path(c["path"]).is_file()]
                    target = None
                    target_offset = None
                    for candidate in candidates:
                        free_row = db.execute(
                            "SELECT member_offset,length FROM free_extents WHERE member_id=? AND length>=? "
                            "ORDER BY member_offset LIMIT 1",
                            (candidate["member_id"], extent["length"])
                        ).fetchone()
                        if free_row:
                            target = candidate
                            target_offset = int(free_row["member_offset"])
                            remain = int(free_row["length"]) - extent["length"]
                            db.execute("DELETE FROM free_extents WHERE member_id=? AND member_offset=?",
                                       (candidate["member_id"], target_offset))
                            if remain:
                                db.execute("INSERT INTO free_extents(member_id,member_offset,length) VALUES(?,?,?)",
                                           (candidate["member_id"], target_offset + extent["length"], remain))
                            break
                        if candidate["capacity_bytes"] - candidate["next_offset"] >= extent["length"]:
                            target = candidate
                            target_offset = int(candidate["next_offset"])
                            db.execute("UPDATE members SET next_offset=next_offset+? WHERE member_id=?",
                                       (extent["length"], candidate["member_id"]))
                            break
                    if target is None:
                        db.rollback()
                        raise BlockPoolError("Free space is too fragmented to evacuate the next extent.")
                    destination = self._device_for(target["member_id"])
                    # Keep the SQLite write transaction open during the bounded
                    # extent copy so another process cannot allocate this range.
                    destination.write(target_offset, payload)
                    destination.flush()
                    verified = destination.read(target_offset, extent["length"])
                    if len(verified) != extent["length"] or hashlib.sha256(verified).digest() != digest:
                        db.rollback()
                        raise BlockPoolError("Destination verification failed; source mapping was retained.")
                    db.execute("UPDATE extents SET member_id=?,member_offset=? WHERE logical_start=?",
                               (target["member_id"], target_offset, extent["logical_start"]))
                    db.execute("INSERT INTO free_extents(member_id,member_offset,length) VALUES(?,?,?)",
                               (member_id, extent["member_offset"], extent["length"]))
                    db.execute("INSERT INTO io_journal(operation,logical_offset,byte_length,status) "
                               "VALUES('MIGRATE',?,?,'VERIFIED_COMMIT')",
                               (extent["logical_start"], extent["length"]))
                    db.commit()
                    committed = True
                if committed:
                    moved += 1
        return {"member_id": member_id, "extents_moved": moved,
                "source_ranges_released": moved, "verification": "sha256-readback"}

    def remove_member(self, member_id: str) -> None:
        """Deregister an empty member. The backing file is left untouched."""
        with self._lock:
            self._replay()
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                member = db.execute("SELECT path FROM members WHERE member_id=?", (member_id,)).fetchone()
                if member is None:
                    raise KeyError(member_id)
                if db.execute("SELECT 1 FROM extents WHERE member_id=?", (member_id,)).fetchone():
                    raise BlockPoolError("Evacuate the member before removing it.")
                db.execute("DELETE FROM members WHERE member_id=?", (member_id,))
                db.commit()
            self._devices.pop(member_id, None)
            marker = self._claim_path(Path(member["path"]))
            if marker.is_file() and marker.read_text(encoding="ascii").strip() == self.pool_id:
                marker.unlink()

    def mapping(self) -> list[dict]:
        with self._db() as db:
            rows = db.execute(
                "SELECT logical_start,length,member_id,member_offset,state FROM extents "
                "ORDER BY logical_start"
            ).fetchall()
        return [dict(row) for row in rows]

    # -- pool-level redo journal --------------------------------------------
    def _record(self, operation: str, offset: int, length: int, status: str):
        with self._db() as db:
            last = db.execute("INSERT INTO io_journal(operation,logical_offset,byte_length,status) "
                              "VALUES(?,?,?,?)", (operation, offset, length, status)).lastrowid
            db.execute("DELETE FROM io_journal WHERE sequence<=?", (last - self.journal_retention,))

    def _journal(self, offset: int, payload: bytes):
        header = json.dumps({"offset": offset, "length": len(payload),
                             "sha256": hashlib.sha256(payload).hexdigest()}).encode("ascii")
        temporary = self.write_journal.with_suffix(".tmp")
        with temporary.open("wb") as stream:
            stream.write(header + b"\n" + payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, self.write_journal)
        DurableFileBlockDevice._sync_directory(self.root)

    def _load_journal(self) -> tuple[int, bytes] | None:
        if not self.write_journal.exists():
            return None
        header, _, payload = self.write_journal.read_bytes().partition(b"\n")
        try:
            record = json.loads(header)
            intact = (record["length"] == len(payload)
                      and record["sha256"] == hashlib.sha256(payload).hexdigest()
                      and isinstance(record["offset"], int))
        except (ValueError, KeyError, TypeError):
            intact = False
        if not intact:
            raise BlockPoolError("Pool write journal is corrupt; refusing I/O.")
        return record["offset"], payload

    def _pending_range(self) -> tuple[int, int]:
        offset, payload = self._load_journal()
        return offset, offset + len(payload)

    def _drop_journal(self):
        if self.write_journal.exists():
            self.write_journal.unlink()
            DurableFileBlockDevice._sync_directory(self.root)

    @staticmethod
    def _apply(targets, payload):
        cursor = 0
        for device, physical, count in targets:
            device.write(physical, payload[cursor:cursor + count])
            cursor += count

    def _replay(self):
        """Finish an interrupted multi-extent write. Caller holds the pool lock."""
        record = self._load_journal()
        if record is None:
            return
        offset, payload = record
        targets = [(self._device_for(extent["member_id"]), physical, count)
                   for extent, physical, count in self._segments(offset, len(payload))]
        self._apply(targets, payload)
        self._drop_journal()

    # -- member ownership and free space -------------------------------------
    @staticmethod
    def _claim_path(path: Path) -> Path:
        return path.with_name(path.name + ".jpusd-owner")

    def _claim(self, path: Path) -> bool:
        """Mark a backing file as owned by this pool. True if newly claimed."""
        marker = self._claim_path(path)
        try:
            with marker.open("x", encoding="ascii") as stream:
                stream.write(self.pool_id)
                stream.flush()
                os.fsync(stream.fileno())
            return True
        except FileExistsError:
            if marker.read_text(encoding="ascii").strip() != self.pool_id:
                raise BlockPoolError(
                    f"{path.name} is claimed by another pool. If that pool is gone, delete "
                    f"{marker.name} after confirming the data is not needed."
                )
            return False

    def _scrub(self, member_id: str, offset: int, length: int):
        """Zero a reused range so new capacity never exposes earlier data."""
        device = self._device_for(member_id)
        for start in range(offset, offset + length, 1024 * 1024):
            count = min(1024 * 1024, offset + length - start)
            if device.read(start, count).count(0) != count:
                device.write(start, bytes(count))

    # -- lifecycle -----------------------------------------------------------
    def shrink(self, capacity_bytes: int, *, discard_data: bool = False) -> dict:
        """Release whole extents from the end of the virtual disk."""
        with self._lock:
            self._replay()
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                current = db.execute("SELECT COALESCE(MAX(logical_start+length),0) AS n FROM extents").fetchone()["n"]
                boundary = capacity_bytes == 0 or db.execute(
                    "SELECT 1 FROM extents WHERE logical_start+length=?", (capacity_bytes,)).fetchone()
                if not boundary or capacity_bytes >= current:
                    raise BlockPoolError("New capacity must be a smaller size that ends on an extent boundary.")
                if not discard_data:
                    raise BlockPoolError("Shrinking destroys data past the new size; pass discard_data=True.")
                db.execute("INSERT INTO free_extents(member_id,member_offset,length) "
                           "SELECT member_id,member_offset,length FROM extents WHERE logical_start>=?",
                           (capacity_bytes,))
                db.execute("DELETE FROM extents WHERE logical_start>=?", (capacity_bytes,))
                db.commit()
        return {"capacity_bytes": capacity_bytes, "released_bytes": current - capacity_bytes}

    def check(self) -> dict:
        """Read-only consistency check of the mapping and its backing files."""
        problems = []
        with self._lock, self._db() as db:
            members = db.execute("SELECT * FROM members ORDER BY member_id").fetchall()
            for member in members:
                path = Path(member["path"])
                if not path.is_file():
                    problems.append(f"member {member['member_id']}: backing file is missing")
                elif path.stat().st_size != member["capacity_bytes"]:
                    problems.append(f"member {member['member_id']}: backing file size changed")
                if not member["online"]:
                    problems.append(f"member {member['member_id']}: offline")
                end = 0
                ranges = db.execute(
                    "SELECT member_offset,length FROM extents WHERE member_id=? UNION ALL "
                    "SELECT member_offset,length FROM free_extents WHERE member_id=? ORDER BY member_offset",
                    (member["member_id"], member["member_id"])).fetchall()
                for extent in ranges:
                    if extent["member_offset"] < end:
                        problems.append(f"member {member['member_id']}: overlapping ranges at {extent['member_offset']}")
                    end = extent["member_offset"] + extent["length"]
                    if end > member["capacity_bytes"]:
                        problems.append(f"member {member['member_id']}: range beyond capacity")
            cursor = 0
            for extent in db.execute("SELECT * FROM extents ORDER BY logical_start").fetchall():
                if extent["logical_start"] != cursor:
                    problems.append(f"virtual address gap or overlap at {cursor}")
                cursor = extent["logical_start"] + extent["length"]
        if self.write_journal.exists():
            problems.append("an interrupted write is waiting to be replayed")
        return {"healthy": not problems, "problems": problems}

"""Persistent virtual disks carved from a RedundantArray.

Released space is zeroed before it returns to the free list, so a new virtual
disk can never observe another disk's old data.
"""
from __future__ import annotations

import sqlite3
import uuid
from contextlib import contextmanager

from .array import ArrayError, RedundantArray
from .filelock import ProcessLock


class VirtualDiskManager:
    def __init__(self, array: RedundantArray):
        self.array = array
        self.db_path = array.root / "vdisks.sqlite3"
        self.unit = max(array.chunk, 1 << 20)
        self._lock = ProcessLock(array.root / "vdisks.lock")
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS disks(id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE,
                    size INTEGER NOT NULL, attached INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS extents(start INTEGER PRIMARY KEY, disk TEXT NOT NULL,
                    ordinal INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'used',
                    UNIQUE(disk,ordinal));
            """)
        with self._lock:
            self._finish_releases()

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            yield db
        finally:
            db.close()

    def _units(self, size: int) -> int:
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0 or size % self.unit:
            raise ValueError(f"size must be a positive multiple of {self.unit} bytes")
        return size // self.unit

    def _total_units(self) -> int:
        return self.array.capacity()["usable_bytes"] // self.unit

    def _get(self, db, disk_id: str):
        row = db.execute("SELECT id,name,size,attached FROM disks WHERE id=?", (disk_id,)).fetchone()
        if row is None:
            raise KeyError(disk_id)
        return row

    def _allocate(self, db, disk_id: str, count: int, first_ordinal: int) -> None:
        used = {start for (start,) in db.execute("SELECT start FROM extents")}
        free = [u for u in range(self._total_units()) if u * self.unit not in used]
        if len(free) < count:
            raise ArrayError("Not enough free capacity in the pool.")
        db.executemany("INSERT INTO extents(start,disk,ordinal) VALUES(?,?,?)",
                       [(u * self.unit, disk_id, first_ordinal + i) for i, u in enumerate(free[:count])])

    def create(self, name: str, size: int) -> dict:
        if not name or not name.strip() or len(name) > 128:
            raise ValueError("A name of 1-128 characters is required.")
        count, disk_id = self._units(size), str(uuid.uuid4())
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute("INSERT INTO disks(id,name,size) VALUES(?,?,?)", (disk_id, name, size))
                self._allocate(db, disk_id, count, 0)
                db.execute("COMMIT")
            except sqlite3.IntegrityError as exc:
                db.execute("ROLLBACK")
                raise ArrayError("A virtual disk with that name already exists.") from exc
            except Exception:
                db.execute("ROLLBACK")
                raise
        return self.info(disk_id)

    def resize(self, disk_id: str, size: int, *, allow_shrink: bool = False) -> dict:
        count = self._units(size)
        with self._lock:
            with self._db() as db:
                _, _, current, attached = self._get(db, disk_id)
                if size < current:
                    if not allow_shrink:
                        raise ArrayError("Shrinking discards data; pass allow_shrink=True to confirm.")
                    if attached:
                        raise ArrayError("Detach the virtual disk before shrinking it.")
                db.execute("BEGIN IMMEDIATE")
                try:
                    if size > current:
                        self._allocate(db, disk_id, count - current // self.unit, current // self.unit)
                    else:
                        db.execute("UPDATE extents SET state='releasing',disk=disk||':released:'||start "
                                   "WHERE disk=? AND ordinal>=?", (disk_id, count))
                    db.execute("UPDATE disks SET size=? WHERE id=?", (size, disk_id))
                    db.execute("COMMIT")
                except Exception:
                    db.execute("ROLLBACK")
                    raise
            self._finish_releases()
        return self.info(disk_id)

    def delete(self, disk_id: str, *, confirm_name: str) -> None:
        with self._lock:
            with self._db() as db:
                _, name, _, attached = self._get(db, disk_id)
                if attached:
                    raise ArrayError("Detach the virtual disk before deleting it.")
                if confirm_name != name:
                    raise ArrayError("Confirmation name does not match; nothing was deleted.")
                db.execute("BEGIN IMMEDIATE")
                db.execute("UPDATE extents SET state='releasing',disk=disk||':released:'||start "
                           "WHERE disk=?", (disk_id,))
                db.execute("DELETE FROM disks WHERE id=?", (disk_id,))
                db.execute("COMMIT")
            self._finish_releases()

    def _finish_releases(self) -> None:
        """Zero released extents, then free them. Safe to repeat after a crash."""
        with self._db() as db:
            pending = [s for (s,) in db.execute("SELECT start FROM extents WHERE state='releasing'")]
        for start in pending:
            try:
                self.array.write(start, bytes(self.unit))
            except ArrayError:
                continue  # stays reserved until the array is healthy enough to erase it
            with self._db() as db:
                db.execute("DELETE FROM extents WHERE start=?", (start,))

    def set_attached(self, disk_id: str, attached: bool) -> None:
        with self._lock, self._db() as db:
            self._get(db, disk_id)
            db.execute("UPDATE disks SET attached=? WHERE id=?", (int(attached), disk_id))

    def info(self, disk_id: str) -> dict:
        with self._db() as db:
            disk_id, name, size, attached = self._get(db, disk_id)
        health = self.array.capacity()
        return {"id": disk_id, "name": name, "size_bytes": size, "attached": bool(attached),
                "sector_size": self.array.sector_size, "redundancy": health["level"],
                "health": health["health"]}

    def list(self) -> list[dict]:
        with self._db() as db:
            ids = [i for (i,) in db.execute("SELECT id FROM disks ORDER BY name")]
        return [self.info(i) for i in ids]

    def pool_capacity(self) -> dict:
        with self._db() as db:
            used = db.execute("SELECT COUNT(*) FROM extents").fetchone()[0]
        total = self._total_units()
        return {"usable_bytes": total * self.unit, "allocated_bytes": used * self.unit,
                "free_bytes": (total - used) * self.unit}

    def _segments(self, disk_id: str, offset: int, length: int):
        with self._db() as db:
            _, _, size, attached = self._get(db, disk_id)
            if not attached:
                raise ArrayError("Virtual disk is not attached.")
            if offset < 0 or length < 0 or offset + length > size:
                raise ArrayError("I/O exceeds virtual disk capacity.")
            if offset % self.array.sector_size or length % self.array.sector_size:
                raise ValueError("I/O must be sector aligned.")
            table = dict(db.execute("SELECT ordinal,start FROM extents WHERE disk=?", (disk_id,)))
        end = offset + length
        while offset < end:
            ordinal, within = divmod(offset, self.unit)
            take = min(self.unit - within, end - offset)
            yield table[ordinal] + within, take
            offset += take

    def read(self, disk_id: str, offset: int, length: int) -> bytes:
        with self._lock:
            return b"".join(self.array.read(a, n) for a, n in self._segments(disk_id, offset, length))

    def write(self, disk_id: str, offset: int, data: bytes) -> None:
        with self._lock:
            cursor = 0
            for address, count in list(self._segments(disk_id, offset, len(data))):
                self.array.write(address, data[cursor:cursor + count])
                cursor += count

    def flush(self, disk_id: str) -> None:
        with self._db() as db:
            self._get(db, disk_id)
        self.array.flush()

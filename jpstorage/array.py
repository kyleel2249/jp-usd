"""Redundant multi-member array: span, stripe, mirror, RAID-5 and RAID-6.

Userspace reference engine over regular files. It defines the on-disk semantics
the Windows service follows; it is NOT a physical-disk or kernel backend.

Durability model: every stripe-row update is first committed to a SQLite redo
journal (WAL, synchronous=FULL) with a digest, then applied to the members and
fsynced, then retired. Opening the array replays the journal, which closes the
RAID write hole. A multi-row write is atomic per row, not as a whole (the same
contract as a physical disk). Per-chunk CRC32 lets reads and scrubs locate
silent corruption and repair it from redundancy.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import struct
import uuid
import zlib
from contextlib import contextmanager
from pathlib import Path

from .filelock import ProcessLock

HEADER_BYTES = 4096
MAGIC = "JPUSD-ARRAY-MEMBER-1"
# level -> (minimum members, maximum tolerated failures; None means n-1)
LEVELS = {"span": (1, 0), "stripe": (2, 0), "mirror": (2, None), "raid5": (3, 1), "raid6": (4, 2)}


class ArrayError(RuntimeError):
    pass


class ArrayDegradedError(ArrayError):
    """Too few usable members to complete the request safely."""


# ---- GF(2^8) helpers (polynomial 0x11D, generator 2) ----
_EXP = [0] * 510
_LOG = [0] * 256
_v = 1
for _i in range(255):
    _EXP[_i] = _EXP[_i + 255] = _v
    _LOG[_v] = _i
    _v <<= 1
    if _v & 0x100:
        _v ^= 0x11D
_TABLES: dict[int, bytes] = {}


def _gmul(block: bytes, coefficient: int) -> bytes:
    table = _TABLES.get(coefficient)
    if table is None:
        log = _LOG[coefficient]
        table = bytes(_EXP[log + _LOG[x]] if x else 0 for x in range(256))
        _TABLES[coefficient] = table
    return block.translate(table)


def _ginv(value: int) -> int:
    return _EXP[255 - _LOG[value]]


def _xor(*blocks: bytes) -> bytes:
    total = 0
    for block in blocks:
        total ^= int.from_bytes(block, "little")
    return total.to_bytes(len(blocks[0]), "little")


def _parity(data: list[bytes], count: int) -> list[bytes]:
    out = [_xor(*data)]
    if count == 2:
        out.append(_xor(*(_gmul(block, _EXP[i]) for i, block in enumerate(data))))
    return out


def _solve_row(data: list, p: bytes | None, q: bytes | None, chunk: int) -> list:
    """Fill the None entries of a parity row's data chunks from P and/or Q."""
    missing = [i for i, block in enumerate(data) if block is None]
    if not missing:
        return data
    zero = bytes(chunk)
    known = [(i, block) for i, block in enumerate(data) if block is not None]
    if len(missing) == 1 and p is not None:
        data[missing[0]] = _xor(p, zero, *(block for _, block in known))
    elif len(missing) == 1 and q is not None:
        x = missing[0]
        partial = _xor(q, zero, *(_gmul(block, _EXP[i]) for i, block in known))
        data[x] = _gmul(partial, _ginv(_EXP[x]))
    elif len(missing) == 2 and p is not None and q is not None:
        x, y = missing
        a = _xor(p, zero, *(block for _, block in known))
        b = _xor(q, zero, *(_gmul(block, _EXP[i]) for i, block in known))
        dx = _gmul(_xor(b, _gmul(a, _EXP[y])), _ginv(_EXP[x] ^ _EXP[y]))
        data[x], data[y] = dx, _xor(a, dx)
    else:
        raise ArrayDegradedError("Not enough surviving members to reconstruct this stripe.")
    return data


def _same_file(first: Path, second: Path) -> bool:
    """True for two names of one file (hard links), which cannot fail independently."""
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def _fsync_path(path: Path) -> None:
    fd = os.open(path, os.O_RDWR | getattr(os, "O_BINARY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class RedundantArray:
    def __init__(self, root: str | os.PathLike[str]):
        self.root = Path(root).resolve()
        self.db_path = self.root / "array.sqlite3"
        if not self.db_path.is_file():
            raise ArrayError("No array exists here; use RedundantArray.create().")
        self._lock = ProcessLock(self.root / "array.lock")
        with self._db() as db:
            meta = dict(db.execute("SELECT key,value FROM meta").fetchall())
        if meta.get("schema") != "1":
            raise ArrayError("Unsupported array metadata schema.")
        self.level = meta["level"]
        self.uuid = meta["uuid"]
        self.chunk = int(meta["chunk"])
        self.sector_size = int(meta["sector"])
        self.recover()

    # ---- metadata ----
    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            yield db
        finally:
            db.close()

    @classmethod
    def create(cls, root, level: str, members, *, chunk_size: int = 65536,
               sector_size: int = 512) -> "RedundantArray":
        """Initialise an array over existing, empty (all-zero) member image files."""
        if level not in LEVELS:
            raise ValueError(f"level must be one of {sorted(LEVELS)}")
        if sector_size not in (512, 4096):
            raise ValueError("sector_size must be 512 or 4096")
        if chunk_size < 4096 or chunk_size > 1 << 20 or chunk_size & (chunk_size - 1):
            raise ValueError("chunk_size must be a power of two from 4 KiB to 1 MiB")
        paths = [Path(m).resolve() for m in members]
        if len(paths) < LEVELS[level][0]:
            raise ValueError(f"{level} requires at least {LEVELS[level][0]} members")
        if len(set(paths)) != len(paths) or any(
                _same_file(a, b) for i, a in enumerate(paths) for b in paths[i + 1:]):
            raise ValueError("member paths must be unique files")
        root = Path(root).resolve()
        root.mkdir(parents=True, exist_ok=True)
        if (root / "array.sqlite3").exists():
            raise ArrayError("An array already exists here.")
        rows = [cls._check_blank(path, chunk_size) for path in paths]
        if level != "span":
            rows = [min(rows)] * len(rows)
        array_uuid = str(uuid.uuid4())
        temporary = root / "array.sqlite3.new"
        temporary.unlink(missing_ok=True)
        db = sqlite3.connect(temporary, isolation_level=None)
        try:
            db.executescript("""
                PRAGMA synchronous=FULL;
                CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE members(slot INTEGER PRIMARY KEY, uuid TEXT NOT NULL UNIQUE,
                    path TEXT NOT NULL UNIQUE, rows INTEGER NOT NULL, state TEXT NOT NULL,
                    cursor INTEGER NOT NULL DEFAULT 0, online INTEGER NOT NULL DEFAULT 1);
                CREATE TABLE crc(slot INTEGER, row INTEGER, value INTEGER NOT NULL,
                    PRIMARY KEY(slot,row));
                CREATE TABLE journal(id INTEGER PRIMARY KEY AUTOINCREMENT,
                    payload BLOB NOT NULL, digest TEXT NOT NULL);
            """)
            db.executemany("INSERT INTO meta VALUES(?,?)", [
                ("schema", "1"), ("level", level), ("uuid", array_uuid),
                ("chunk", str(chunk_size)), ("sector", str(sector_size))])
            for slot, (path, count) in enumerate(zip(paths, rows)):
                member_uuid = str(uuid.uuid4())
                cls._write_header(path, array_uuid, member_uuid, slot)
                db.execute("INSERT INTO members(slot,uuid,path,rows,state) VALUES(?,?,?,?,'ok')",
                           (slot, member_uuid, str(path), count))
        finally:
            db.close()
        os.replace(temporary, root / "array.sqlite3")
        return cls(root)

    @staticmethod
    def _check_blank(path: Path, chunk: int) -> int:
        if not path.is_file():
            raise ArrayError(f"Member must be an existing regular file: {path}")
        size = path.stat().st_size
        rows = (size - HEADER_BYTES) // chunk
        if rows < 1:
            raise ArrayError(f"Member is too small: {path}")
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1 << 20), b""):
                if block.count(0) != len(block):
                    raise ArrayError(f"Refusing to use a member that already contains data: {path}")
        return rows

    @staticmethod
    def _write_header(path: Path, array_uuid: str, member_uuid: str, slot: int) -> None:
        body = json.dumps({"magic": MAGIC, "array": array_uuid, "member": member_uuid,
                           "slot": slot}, sort_keys=True).encode("ascii")
        blob = (struct.pack("<II", len(body), zlib.crc32(body)) + body).ljust(HEADER_BYTES, b"\0")
        with path.open("r+b") as stream:
            stream.write(blob)
            stream.flush()
            os.fsync(stream.fileno())

    @staticmethod
    def _read_header(path: Path) -> dict | None:
        try:
            with path.open("rb") as stream:
                blob = stream.read(HEADER_BYTES)
            length, checksum = struct.unpack_from("<II", blob)
            body = blob[8:8 + length]
            if len(body) != length or zlib.crc32(body) != checksum:
                return None
            header = json.loads(body)
            return header if header.get("magic") == MAGIC else None
        except (OSError, ValueError, struct.error):
            return None

    def members(self) -> list[dict]:
        with self._db() as db:
            rows = db.execute("SELECT slot,uuid,path,rows,state,cursor,online FROM members "
                              "ORDER BY slot").fetchall()
        out = []
        for slot, member_uuid, path, count, state, cursor, online in rows:
            header = self._read_header(Path(path))
            identity = bool(header and header.get("member") == member_uuid
                            and header.get("array") == self.uuid and header.get("slot") == slot)
            complete = identity and Path(path).stat().st_size >= HEADER_BYTES + count * self.chunk
            out.append({"slot": slot, "uuid": member_uuid, "path": path, "rows": count,
                        "state": state, "cursor": cursor, "online": bool(online),
                        "present": complete})
        return out

    @staticmethod
    def _usable(member: dict, row: int) -> bool:
        if not (member["online"] and member["present"]):
            return False
        return member["state"] == "ok" or (member["state"] == "rebuilding" and row < member["cursor"])

    # ---- geometry ----
    def _parity_count(self) -> int:
        return {"raid5": 1, "raid6": 2}.get(self.level, 0)

    def _data_per_row(self, count: int) -> int:
        if self.level == "stripe":
            return count
        if self._parity_count():
            return count - self._parity_count()
        return 1

    def _parity_slots(self, row: int, count: int) -> list[int]:
        first = count - 1 - (row % count)
        return [(first + i) % count for i in range(self._parity_count())]

    def chunk_count(self, members: list[dict] | None = None) -> int:
        members = members or self.members()
        if self.level == "span":
            return sum(m["rows"] for m in members)
        return members[0]["rows"] * self._data_per_row(len(members))

    def capacity(self) -> dict:
        members = self.members()
        usable = self.chunk_count(members) * self.chunk
        lost = [m for m in members if not (m["online"] and m["present"] and m["state"] == "ok")]
        count = len(members)
        tolerance = count - 1 if self.level == "mirror" else LEVELS[self.level][1]
        health = "healthy" if not lost else "degraded" if len(lost) <= tolerance else "failed"
        return {"level": self.level, "members": count, "usable_bytes": usable,
                "raw_bytes": sum(Path(m["path"]).stat().st_size for m in members if m["present"]),
                "tolerates_failures": tolerance, "unavailable_members": len(lost), "health": health}

    # ---- chunk I/O ----
    def _raw_read(self, member: dict, row: int) -> bytes | None:
        """Return the chunk, or None if the member cannot supply a verified copy."""
        if not self._usable(member, row):
            return None
        try:
            with open(member["path"], "rb") as stream:
                stream.seek(HEADER_BYTES + row * self.chunk)
                data = stream.read(self.chunk)
        except OSError:
            return None
        if len(data) != self.chunk:
            return None
        with self._db() as db:
            found = db.execute("SELECT value FROM crc WHERE slot=? AND row=?",
                               (member["slot"], row)).fetchone()
        if found is None:
            return data if data.count(0) == len(data) else None
        return data if zlib.crc32(data) == found[0] else None

    def _locate(self, index: int, members: list[dict]) -> tuple[int, int]:
        """Map a logical chunk index to (row, data position within the row)."""
        if self.level == "span":
            for member in members:
                if index < member["rows"]:
                    return index, member["slot"]
                index -= member["rows"]
            raise ArrayError("Chunk index out of range.")
        return divmod(index, self._data_per_row(len(members)))

    def _row_data(self, row: int, members: list[dict], wanted: int) -> bytes:
        count = len(members)
        if self.level in ("span", "stripe"):
            data = self._raw_read(members[wanted], row)
            if data is None:
                raise ArrayDegradedError(f"Member {wanted} is unavailable or corrupt and has no redundancy.")
            return data
        if self.level == "mirror":
            for member in members:
                data = self._raw_read(member, row)
                if data is not None:
                    return data
            raise ArrayDegradedError("No mirror copy is readable.")
        parity = self._parity_slots(row, count)
        data_slots = [s for s in range(count) if s not in parity]
        direct = self._raw_read(members[data_slots[wanted]], row)
        return direct if direct is not None else self._load_row(row, members)[wanted]

    def _load_row(self, row: int, members: list[dict]) -> list[bytes]:
        parity = self._parity_slots(row, len(members))
        data_slots = [s for s in range(len(members)) if s not in parity]
        data = [self._raw_read(members[s], row) for s in data_slots]
        checks = [self._raw_read(members[s], row) for s in parity]
        return _solve_row(data, checks[0], checks[1] if len(checks) == 2 else None, self.chunk)

    # ---- journalled updates ----
    def _commit(self, writes: list[tuple[int, int, bytes]], stale: list[int]) -> None:
        header = json.dumps([[slot, row] for slot, row, _ in writes]).encode("ascii")
        payload = struct.pack("<I", len(header)) + header + b"".join(data for *_, data in writes)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            # Persist staleness together with the intent: a member that misses
            # this write must never be read again until it has been rebuilt.
            for slot in stale:
                db.execute("UPDATE members SET state='stale',cursor=0 WHERE slot=?", (slot,))
            db.execute("INSERT INTO journal(payload,digest) VALUES(?,?)",
                       (payload, hashlib.sha256(payload).hexdigest()))
            db.execute("COMMIT")
        self.recover()

    def recover(self) -> dict:
        with self._lock:
            with self._db() as db:
                entries = db.execute("SELECT id,payload,digest FROM journal ORDER BY id").fetchall()
            replayed = 0
            for entry_id, payload, digest in entries:
                if hashlib.sha256(payload).hexdigest() != digest:
                    raise ArrayError("Array journal is corrupt; refusing to replay it.")
                length = struct.unpack_from("<I", payload)[0]
                targets = json.loads(payload[4:4 + length])
                members = self.members()
                if self.level not in ("span", "stripe"):
                    # Retiring the entry marks every member that misses it stale. If that
                    # would leave too few good ones (typically disks not attached yet after
                    # a restart), keep the entry and change nothing.
                    absent = {s for s, _ in targets
                              if not (members[s]["online"] and members[s]["present"])}
                    newly_lost = any(members[s]["state"] == "ok" for s in absent)
                    good = sum(1 for m in members if m["slot"] not in absent
                               and m["online"] and m["present"] and m["state"] == "ok")
                    needed = 1 if self.level == "mirror" else len(members) - LEVELS[self.level][1]
                    if newly_lost and good < needed:
                        return {"replayed": replayed, "pending": True}
                offset, applied, missed = 4 + length, [], set()
                for slot, row in targets:
                    data = payload[offset:offset + self.chunk]
                    offset += self.chunk
                    member = members[slot]
                    if not (member["online"] and member["present"]):
                        missed.add(slot)
                        continue
                    with open(member["path"], "r+b") as stream:
                        stream.seek(HEADER_BYTES + row * self.chunk)
                        stream.write(data)
                        stream.flush()
                        os.fsync(stream.fileno())
                    applied.append((slot, row, zlib.crc32(data)))
                if missed and self.level in ("span", "stripe"):
                    return {"replayed": replayed, "pending": True}
                with self._db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    for slot in missed:
                        db.execute("UPDATE members SET state='stale',cursor=0 WHERE slot=?", (slot,))
                    db.executemany("INSERT OR REPLACE INTO crc VALUES(?,?,?)", applied)
                    db.execute("DELETE FROM journal WHERE id=?", (entry_id,))
                    db.execute("COMMIT")
                replayed += 1
            return {"replayed": replayed, "pending": False}

    # ---- block interface ----
    def _check_io(self, offset: int, length: int, capacity: int) -> None:
        for value in (offset, length):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("offset and length must be non-negative integers")
        if offset % self.sector_size or length % self.sector_size:
            raise ValueError(f"I/O must be {self.sector_size}-byte aligned")
        if offset + length > capacity:
            raise ArrayError("I/O exceeds array capacity.")

    def read(self, offset: int, length: int) -> bytes:
        with self._lock:
            if self.level not in ("span", "stripe") and self.recover()["pending"]:
                raise ArrayDegradedError("A journalled write is waiting for missing members.")
            members = self.members()
            self._check_io(offset, length, self.chunk_count(members) * self.chunk)
            out = bytearray()
            end = offset + length
            while offset < end:
                index, within = divmod(offset, self.chunk)
                take = min(self.chunk - within, end - offset)
                row, position = self._locate(index, members)
                out += self._row_data(row, members, position)[within:within + take]
                offset += take
            return bytes(out)

    def write(self, offset: int, data) -> None:
        view = memoryview(bytes(data))
        with self._lock:
            if self.recover()["pending"]:
                raise ArrayDegradedError("A journalled write is waiting for a missing member.")
            members = self.members()
            capacity = self.chunk_count(members) * self.chunk
            self._check_io(offset, len(view), capacity)
            # Group by row so each row is one atomic journal entry.
            rows: dict[tuple[int, int], list] = {}
            consumed = 0
            while consumed < len(view):
                index, within = divmod(offset + consumed, self.chunk)
                take = min(self.chunk - within, len(view) - consumed)
                row, position = self._locate(index, members)
                key = (row, position if self.level == "span" else -1)
                rows.setdefault(key, []).append((position, within, view[consumed:consumed + take]))
                consumed += take
            for (row, _), changes in rows.items():
                self._write_row(row, changes, self.members())

    def _write_row(self, row: int, changes: list, members: list[dict]) -> None:
        count = len(members)
        parity = self._parity_slots(row, count)
        data_slots = [s for s in range(count) if s not in parity]
        writable = [m["online"] and m["present"] and m["state"] != "stale" for m in members]
        if self.level == "mirror":
            targets = list(range(count))
        elif parity:
            targets = [data_slots[p] for p, *_ in changes] + parity
        else:
            targets = [p for p, *_ in changes]
        down = [s for s in range(count) if not writable[s]]
        tolerance = count - 1 if self.level == "mirror" else LEVELS[self.level][1]
        if self.level in ("span", "stripe"):
            down = [s for s in targets if not writable[s]]
        if len(down) > tolerance:
            raise ArrayDegradedError("Too many members are unavailable to write safely.")

        def patched(old: bytes | None, within: int, piece) -> bytes:
            if len(piece) == self.chunk:
                return bytes(piece)
            buffer = bytearray(old)
            buffer[within:within + len(piece)] = piece
            return bytes(buffer)

        writes: list[tuple[int, int, bytes]] = []
        if self.level == "mirror":
            (_, within, piece), = changes
            old = None if len(piece) == self.chunk else self._row_data(row, members, 0)
            block = patched(old, within, piece)
            writes = [(s, row, block) for s in range(count) if writable[s]]
        elif parity:
            data = self._load_row(row, members) if len(changes) < len(data_slots) or any(
                len(piece) != self.chunk for *_, piece in changes) else [None] * len(data_slots)
            for position, within, piece in changes:
                data[position] = patched(data[position], within, piece)
            checks = _parity(data, len(parity))
            changed = {data_slots[p] for p, *_ in changes}
            for position, slot in enumerate(data_slots):
                if slot in changed and writable[slot]:
                    writes.append((slot, row, data[position]))
            writes += [(slot, row, checks[i]) for i, slot in enumerate(parity) if writable[slot]]
        else:
            for position, within, piece in changes:
                old = None
                if len(piece) != self.chunk:
                    old = self._row_data(row, members, position)
                writes.append((position, row, patched(old, within, piece)))
        stale = [] if self.level in ("span", "stripe") else [
            s for s in range(count) if not writable[s] and members[s]["state"] != "stale"]
        self._commit(writes, stale)

    def flush(self) -> None:
        with self._lock:
            if self.recover()["pending"]:
                raise ArrayDegradedError("Unflushed journal entries remain.")
            members = self.members()
            usable = [m for m in members if m["online"] and m["present"] and m["state"] != "stale"]
            tolerance = len(members) - 1 if self.level == "mirror" else LEVELS[self.level][1]
            if len(members) - len(usable) > tolerance:
                raise ArrayDegradedError("Too many members are unavailable to flush.")
            for member in usable:
                _fsync_path(Path(member["path"]))

    # ---- administration ----
    def set_online(self, slot: int, online: bool) -> None:
        """Administratively isolate or restore a member."""
        with self._lock, self._db() as db:
            if db.execute("UPDATE members SET online=? WHERE slot=?",
                          (int(online), slot)).rowcount != 1:
                raise KeyError(slot)

    def add_member(self, path) -> None:
        """Grow a span. Striped and parity layouts require restriping, which is not implemented."""
        if self.level != "span":
            raise ArrayError("Only span arrays can be expanded in place.")
        path = Path(path).resolve()
        with self._lock:
            rows = self._check_blank(path, self.chunk)
            members = self.members()
            slot, member_uuid = len(members), str(uuid.uuid4())
            if any(str(path) == m["path"] or _same_file(path, Path(m["path"])) for m in members):
                raise ArrayError("Path is already a member.")
            self._write_header(path, self.uuid, member_uuid, slot)
            with self._db() as db:
                db.execute("INSERT INTO members(slot,uuid,path,rows,state) VALUES(?,?,?,?,'ok')",
                           (slot, member_uuid, str(path), rows))

    def replace_member(self, slot: int, path) -> None:
        """Substitute a validated blank replacement; data returns only through rebuild()."""
        if self.level in ("span", "stripe"):
            raise ArrayError(f"{self.level} has no redundancy, so a lost member cannot be rebuilt.")
        path = Path(path).resolve()
        with self._lock:
            members = self.members()
            if not 0 <= slot < len(members):
                raise KeyError(slot)
            if any(str(path) == m["path"] or _same_file(path, Path(m["path"])) for m in members):
                raise ArrayError("Replacement is already a member of this array.")
            required = members[slot]["rows"]
            if self._check_blank(path, self.chunk) < required:
                raise ArrayError("Replacement is smaller than the member it replaces.")
            others = sum(1 for m in members if m["slot"] != slot
                         and m["online"] and m["present"] and m["state"] == "ok")
            needed = 1 if self.level == "mirror" else len(members) - LEVELS[self.level][1]
            if others < needed:
                raise ArrayDegradedError("Not enough healthy members to rebuild from.")
            member_uuid = str(uuid.uuid4())
            self._write_header(path, self.uuid, member_uuid, slot)
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("UPDATE members SET uuid=?,path=?,state='rebuilding',cursor=0,online=1 "
                           "WHERE slot=?", (member_uuid, str(path), slot))
                db.execute("DELETE FROM crc WHERE slot=?", (slot,))
                db.execute("COMMIT")

    def rebuild(self, slot: int, *, max_rows: int | None = None) -> dict:
        """Rebuild a stale or replaced member. Resumable: progress is persisted per row."""
        if self.level in ("span", "stripe"):
            raise ArrayError("This layout has no redundancy to rebuild from.")
        done = 0
        with self._lock:
            member = self.members()[slot]
            if not (member["online"] and member["present"]):
                raise ArrayDegradedError("Rebuild target is not available.")
            if member["state"] == "stale":
                with self._db() as db:
                    db.execute("UPDATE members SET state='rebuilding',cursor=0 WHERE slot=?", (slot,))
        while max_rows is None or done < max_rows:
            with self._lock:  # released between rows so foreground I/O can proceed
                members = self.members()
                member = members[slot]
                if member["state"] != "rebuilding" or member["cursor"] >= member["rows"]:
                    break
                row = member["cursor"]
                others = [m if m["slot"] != slot else {**m, "online": False} for m in members]
                if self.level == "mirror":
                    block = self._row_data(row, others, 0)
                else:
                    parity = self._parity_slots(row, len(members))
                    data = self._load_row(row, others)
                    if slot in parity:
                        block = _parity(data, len(parity))[parity.index(slot)]
                    else:
                        block = data[[s for s in range(len(members)) if s not in parity].index(slot)]
                self._commit([(slot, row, block)], [])
                with self._db() as db:
                    db.execute("UPDATE members SET cursor=? WHERE slot=?", (row + 1, slot))
                done += 1
        with self._lock:
            member = self.members()[slot]
            if member["state"] == "rebuilding" and member["cursor"] >= member["rows"]:
                with self._db() as db:
                    db.execute("UPDATE members SET state='ok' WHERE slot=?", (slot,))
                member["state"] = "ok"
        return {"slot": slot, "rows_rebuilt": done, "cursor": member["cursor"],
                "rows": member["rows"], "complete": member["state"] == "ok"}

    def scrub(self, *, repair: bool = True) -> dict:
        """Verify every chunk and parity relation; optionally repair from redundancy."""
        report = {"rows": 0, "corrupt_chunks": 0, "parity_mismatches": 0,
                  "repaired": 0, "unrecoverable": []}
        with self._lock:
            self.recover()
            members = self.members()
            total = max(m["rows"] for m in members)
        for row in range(total):
            with self._lock:
                members = self.members()
                live = [m for m in members if row < m["rows"] and self._usable(m, row)]
                chunks = {m["slot"]: self._raw_read(m, row) for m in live}
                bad = [slot for slot, data in chunks.items() if data is None]
                report["rows"] += 1
                report["corrupt_chunks"] += len(bad)
                fixes: dict[int, bytes] = {}
                try:
                    if self.level in ("span", "stripe"):
                        if bad:
                            report["unrecoverable"].append(row)
                        continue
                    if self.level == "mirror":
                        good = [d for d in chunks.values() if d is not None]
                        if not good:
                            raise ArrayDegradedError("no good copy")
                        fixes = {s: good[0] for s, d in chunks.items() if d != good[0]}
                        report["parity_mismatches"] += sum(
                            1 for d in chunks.values() if d is not None and d != good[0])
                    else:
                        parity = self._parity_slots(row, len(members))
                        data = self._load_row(row, members)
                        data_slots = [s for s in range(len(members)) if s not in parity]
                        expected = dict(zip(data_slots, data))
                        expected.update(zip(parity, _parity(data, len(parity))))
                        for slot, current in chunks.items():
                            if current != expected[slot]:
                                fixes[slot] = expected[slot]
                                if current is not None:
                                    report["parity_mismatches"] += 1
                except ArrayDegradedError:
                    report["unrecoverable"].append(row)
                    continue
                if repair and fixes:
                    self._commit([(s, row, d) for s, d in fixes.items()], [])
                    report["repaired"] += len(fixes)
        report["clean"] = not (report["corrupt_chunks"] or report["parity_mismatches"]
                               or report["unrecoverable"])
        return report

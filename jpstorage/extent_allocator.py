"""Crash-consistent, mirrored metadata extent allocator.

This is a metadata/allocator engine with an injected member catalogue. It does
NOT open PhysicalDrive, issue raw disk writes, discover partition gaps, or
reserve physical sectors. A production device provider must implement those
operations and supply stable identities before this allocator can be wired to
real media.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from pathlib import Path
from typing import Any

from .filelock import ProcessLock


class ExtentAllocatorError(RuntimeError):
    pass


class MetadataQuorumError(ExtentAllocatorError):
    pass


class MetadataCorruptionError(ExtentAllocatorError):
    pass


class TransactionalExtentAllocator:
    """Two-copy metadata allocator; mutations require both metadata roots.

    Each generation's snapshot is written and fsynced to both roots before a
    commit marker is written to either root. A generation is committed only
    when its marker exists and validates on *both* roots. Recovery therefore
    rolls back a crash between marker writes to the previous common generation.
    """

    FORMAT = 1

    def __init__(self, metadata_roots: tuple[str | os.PathLike[str], str | os.PathLike[str]]):
        if len(metadata_roots) != 2:
            raise ValueError("exactly two independent metadata roots are required")
        self.roots = tuple(Path(p).resolve() for p in metadata_roots)
        if self.roots[0] == self.roots[1] or self.roots[0] in self.roots[1].parents or self.roots[1] in self.roots[0].parents:
            raise ValueError("metadata roots must be distinct and non-nested")
        for root in self.roots:
            root.mkdir(parents=True, exist_ok=True)
        # The lock file sits beside the first root so it never counts as metadata.
        self._lock = ProcessLock(self.roots[0].with_name(self.roots[0].name + ".lock"))
        with self._lock:
            self._state = self._recover_or_initialize()

    @staticmethod
    def _canonical(value: Any) -> bytes:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")

    @classmethod
    def _envelope(cls, payload: dict) -> bytes:
        body = {"format": cls.FORMAT, "payload": payload}
        return cls._canonical({**body, "sha256": hashlib.sha256(cls._canonical(body)).hexdigest()})

    @classmethod
    def _decode(cls, path: Path) -> dict | None:
        try:
            value = json.loads(path.read_text(encoding="ascii"))
            if not isinstance(value, dict) or value.get("format") != cls.FORMAT:
                return None
            payload = value.get("payload")
            digest = value.get("sha256")
            body = {"format": cls.FORMAT, "payload": payload}
            if not isinstance(payload, dict) or not isinstance(digest, str):
                return None
            if not hmac.compare_digest(hashlib.sha256(cls._canonical(body)).hexdigest(), digest):
                return None
            return payload
        except (OSError, UnicodeError, ValueError, TypeError):
            return None

    @staticmethod
    def _sync_dir(path: Path) -> None:
        if os.name != "nt":
            fd = os.open(path, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    @classmethod
    def _atomic_write(cls, path: Path, data: bytes) -> None:
        tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            with tmp.open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, path)
            cls._sync_dir(path.parent)
        finally:
            tmp.unlink(missing_ok=True)

    def _snapshot_path(self, root: Path, generation: int) -> Path:
        return root / f"snapshot-{generation:020d}.json"

    def _commit_path(self, root: Path, generation: int) -> Path:
        return root / f"commit-{generation:020d}.json"

    def _recover_or_initialize(self) -> dict:
        committed: list[tuple[int, dict]] = []
        generations: set[int] | None = None
        for root in self.roots:
            local: set[int] = set()
            for marker in root.glob("commit-*.json"):
                try:
                    generation = int(marker.stem.split("-")[1])
                except (IndexError, ValueError):
                    continue
                commit = self._decode(marker)
                snapshot = self._decode(self._snapshot_path(root, generation))
                if commit and snapshot and commit.get("generation") == generation and snapshot.get("generation") == generation:
                    local.add(generation)
            generations = local if generations is None else generations & local
        if not generations:
            # Leftovers of an interrupted first initialisation are safe to redo.
            first = (f"snapshot-{0:020d}.json", f"commit-{0:020d}.json")
            has_files = any(not item.name.startswith(first)
                            for root in self.roots for item in root.iterdir())
            if has_files:
                raise MetadataQuorumError("no common committed metadata generation; refusing to guess")
            initial = {"generation": 0, "members": {}, "extents": [], "transactions": []}
            self._persist_generation(initial)
            return initial
        generation = max(generations)
        copies = [self._decode(self._snapshot_path(root, generation)) for root in self.roots]
        if copies[0] != copies[1]:
            raise MetadataCorruptionError("metadata replicas disagree at the committed generation")
        return copies[0]

    def _persist_generation(self, state: dict) -> None:
        generation = state["generation"]
        del state["transactions"][:-1000]
        snapshot = self._envelope(state)
        commit = self._envelope({"generation": generation})
        # Stage both snapshots first; no commit marker means recovery ignores it.
        for root in self.roots:
            self._atomic_write(self._snapshot_path(root, generation), snapshot)
        # A generation is accepted only after both independent markers exist.
        for root in self.roots:
            self._atomic_write(self._commit_path(root, generation), commit)
        self._prune(generation)

    def _prune(self, newest: int) -> None:
        """Keep the last three generations; recovery needs at most the previous one."""
        for root in self.roots:
            for kind in ("commit", "snapshot"):  # markers go first, so no marker dangles
                for path in root.glob(f"{kind}-*.json"):
                    try:
                        if int(path.stem.split("-")[1]) < newest - 2:
                            path.unlink()
                    except (IndexError, ValueError, OSError):
                        continue

    def _refresh(self) -> None:
        """Pick up generations committed by other processes. Caller holds the lock."""
        self._state = self._recover_or_initialize()

    def _mutate(self, operation: str, detail: dict) -> dict:
        with self._lock:
            self._refresh()
            candidate = json.loads(json.dumps(self._state))
            candidate["generation"] += 1
            candidate["transactions"].append({
                "id": str(uuid.uuid4()), "operation": operation, "detail": detail,
            })
            self._persist_generation(candidate)
            self._state = candidate
            return json.loads(json.dumps(candidate))

    def add_member(self, member_id: str, capacity_bytes: int, sector_size: int = 512, *, identity: dict | None = None) -> dict:
        if not isinstance(member_id, str) or not member_id.strip():
            raise ValueError("member_id is required")
        if isinstance(capacity_bytes, bool) or not isinstance(capacity_bytes, int) or capacity_bytes <= 0:
            raise ValueError("capacity_bytes must be a positive integer")
        if isinstance(sector_size, bool) or not isinstance(sector_size, int) or sector_size < 512 or sector_size & (sector_size - 1):
            raise ValueError("sector_size must be a power of two >= 512")
        if capacity_bytes % sector_size:
            raise ValueError("capacity must be sector aligned")
        if identity is not None:
            if not isinstance(identity, dict):
                raise ValueError("identity must be a JSON object")
            try:
                identity = json.loads(json.dumps(identity, sort_keys=True, allow_nan=False))
            except (TypeError, ValueError) as exc:
                raise ValueError("identity must contain JSON-compatible values") from exc
            if len(self._canonical(identity)) > 16384:
                raise ValueError("identity metadata exceeds 16 KiB")
        with self._lock:
            self._refresh()
            candidate = json.loads(json.dumps(self._state))
            if member_id in candidate["members"]:
                raise ExtentAllocatorError("member identity already exists")
            candidate["generation"] += 1
            candidate["members"][member_id] = {
                "capacity_bytes": capacity_bytes, "sector_size": sector_size, "online": True,
                "identity": identity,
            }
            candidate["transactions"].append({"id": str(uuid.uuid4()), "operation": "member-add", "detail": {"member_id": member_id}})
            self._persist_generation(candidate)
            self._state = candidate
            return self.status()

    def reserve(self, member_id: str, offset: int, length: int, *, reservation_id: str | None = None) -> dict:
        if any(isinstance(x, bool) or not isinstance(x, int) for x in (offset, length)) or offset < 0 or length <= 0:
            raise ValueError("offset and positive length must be integers")
        with self._lock:
            self._refresh()
            member = self._state["members"].get(member_id)
            if member is None or not member["online"]:
                raise ExtentAllocatorError("unknown or offline member")
            sector = member["sector_size"]
            if offset % sector or length % sector or offset + length > member["capacity_bytes"]:
                raise ExtentAllocatorError("reservation is out of bounds or not sector aligned")
            for extent in self._state["extents"]:
                if extent["member_id"] == member_id and offset < extent["offset"] + extent["length"] and extent["offset"] < offset + length:
                    raise ExtentAllocatorError("physical range overlaps an existing reservation")
            rid = reservation_id or str(uuid.uuid4())
            if any(e["reservation_id"] == rid for e in self._state["extents"]):
                raise ExtentAllocatorError("reservation_id already exists")
            candidate = json.loads(json.dumps(self._state))
            candidate["generation"] += 1
            record = {"reservation_id": rid, "member_id": member_id, "offset": offset, "length": length, "state": "RESERVED"}
            candidate["extents"].append(record)
            candidate["transactions"].append({"id": str(uuid.uuid4()), "operation": "reserve", "detail": record})
            self._persist_generation(candidate)
            self._state = candidate
            return dict(record, generation=candidate["generation"])

    def release(self, reservation_id: str) -> dict:
        with self._lock:
            self._refresh()
            candidate = json.loads(json.dumps(self._state))
            match = next((e for e in candidate["extents"] if e["reservation_id"] == reservation_id), None)
            if match is None:
                raise KeyError(reservation_id)
            candidate["extents"].remove(match)
            candidate["generation"] += 1
            candidate["transactions"].append({"id": str(uuid.uuid4()), "operation": "release", "detail": match})
            self._persist_generation(candidate)
            self._state = candidate
            return {"released": reservation_id, "generation": candidate["generation"]}

    def status(self) -> dict:
        with self._lock:
            self._refresh()
            return json.loads(json.dumps(self._state))

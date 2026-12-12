"""Operator actions layered on the engine and topology catalogue."""
from __future__ import annotations

from pathlib import Path

from . import maintenance
from .device_safety import AuditChain
from .engine import StorageError

LOW_SPACE_RATIO = 0.10


class CachedAuditChain(AuditChain):
    """Skip re-hashing the whole log on append while the file is unchanged.

    Explicit verify() calls still re-hash every record.
    """

    def __init__(self, path):
        super().__init__(path)
        self._cache = self._seen = None
        self._appending = False

    def _stat(self):
        try:
            s = self.path.stat()
        except OSError:
            return None
        return (s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)

    def verify(self):
        with self._lock:
            if self._appending and self._cache and self._cache[0] == self._stat():
                self._seen = dict(self._cache[1])
            else:
                self._seen = super().verify()
            return dict(self._seen)

    def append(self, event):
        with self._lock:
            self._appending = True
            try:
                digest = super().append(event)
            finally:
                self._appending = False
            status = {"valid": True, "entries": self._seen["entries"] + 1, "last_hash": digest}
            self._cache = (self._stat(), status)
            return digest


def register_member(engine, path, member_id=None):
    """Reject bad or duplicate paths before any directory is created."""
    target = Path(path).resolve()
    if target == engine.root or engine.root in target.parents:
        raise StorageError("Member cannot be inside metadata root.")
    with engine.lock:
        for member in engine.members():
            if Path(member["path"]) == target:
                raise StorageError("That directory is already a pool member.")
            if member_id and member["id"] == member_id:
                raise StorageError("That member ID is already in use.")
        return engine.add_member(str(target), member_id)


def set_member_enabled(engine, member_id, enabled):
    """A disabled member keeps its copies but receives no new ones."""
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be true or false.")
    with engine.lock:
        if member_id not in {m["id"] for m in engine.members()}:
            raise KeyError(member_id)
        engine.audit.append({"action": "member_state", "member_id": member_id, "enabled": enabled})
        with engine._db() as db:
            db.execute("UPDATE members SET enabled=? WHERE id=?", (int(enabled), member_id))
    return {"id": member_id, "enabled": enabled}


def scrub(engine, repair=False):
    """Verify every object and optionally repair the unhealthy ones."""
    report = {"checked": 0, "healthy": 0, "repaired": [], "failed": []}
    for obj in engine.list_objects():
        if obj["state"] == "PREPARING":
            continue
        try:
            report["checked"] += 1
            if engine.verify(obj["id"])["healthy"]:
                report["healthy"] += 1
                continue
            if repair and maintenance.repair(engine, obj["id"])["state"] == "COMMITTED":
                report["repaired"].append(obj["name"])
            else:
                report["failed"].append(obj["name"])
        except KeyError:
            report["checked"] -= 1  # deleted while scrubbing
        except (StorageError, OSError) as exc:
            report["failed"].append(f"{obj['name']}: {exc}")
    return report


def health(engine):
    """Cheap health summary; does not re-read object data (use scrub for that)."""
    issues = []
    members = engine.members()
    for m in members:
        if not m["online"]:
            issues.append(f"Member offline: {m['path']}")
        elif m["total_bytes"] and m["free_bytes"] / m["total_bytes"] < LOW_SPACE_RATIO:
            issues.append(f"Low space: {m['path']}")
    by_id = {m["id"]: m for m in members}
    with engine._db() as db:
        replicas = db.execute("SELECT object_id,member_id FROM replicas").fetchall()
    for obj in engine.list_objects():
        if obj["state"] != "COMMITTED":
            issues.append(f"{obj['name']} is {obj['state']}")
        holders = [by_id[r["member_id"]] for r in replicas if r["object_id"] == obj["id"]]
        online = [m for m in holders if m["online"]]
        if len(online) < obj["expected_replicas"]:
            issues.append(f"{obj['name']} has {len(online)}/{obj['expected_replicas']} copies online")
        elif obj["expected_replicas"] > 1 and len({m["volume_id"] for m in online}) < 2:
            issues.append(f"{obj['name']}: all copies share one volume")
    if not engine.audit_status()["valid"]:
        issues.append("Audit chain is INVALID")
    return {"healthy": not issues, "issues": issues}


def detach_drive(topology, unique_id, *, confirmation):
    """Remove a drive from a pool plan; metadata only."""
    if confirmation != unique_id:
        raise StorageError("Typed stable device identity confirmation does not match.")
    with topology.lock, topology._db() as db:
        changed = db.execute(
            "UPDATE drives SET pool_id=NULL, topology_mode=? WHERE unique_id=? AND pool_id IS NOT NULL",
            (topology.INDEPENDENT_UNCLASSIFIED, unique_id)).rowcount
    if changed != 1:
        raise KeyError(unique_id)
    return {"unique_id": unique_id, "topology_mode": topology.INDEPENDENT_UNCLASSIFIED}

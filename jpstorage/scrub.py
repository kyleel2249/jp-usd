"""Background integrity scrubbing: re-hash every replica and optionally self-heal."""
from __future__ import annotations
import threading
import time
from pathlib import Path

from . import maintenance
from .engine import StorageEngine, StorageError


class ScrubBusy(RuntimeError):
    pass


def _check_object(engine: StorageEngine, oid: str):
    with engine._db() as db:
        obj = db.execute("SELECT * FROM objects WHERE id=?", (oid,)).fetchone()
        reps = db.execute("SELECT r.*,m.path FROM replicas r JOIN members m ON m.id=r.member_id "
                          "WHERE r.object_id=?", (oid,)).fetchall()
    if obj is None:
        return None
    good = sum(1 for r in reps if engine._matches(Path(r["path"]) / r["relpath"], obj["sha256"]))
    return {"size": obj["size"], "replicas": len(reps), "healthy_replicas": good,
            "healthy": good == len(reps) and len(reps) == obj["expected_replicas"]}


def scrub_all(engine: StorageEngine, auto_repair: bool = False, should_stop=None) -> dict:
    """Verify every non-pending object. With auto_repair, heal what can be healed."""
    started = time.time()
    summary = {"started": started, "auto_repair": bool(auto_repair), "objects_checked": 0,
               "healthy": 0, "unhealthy": 0, "repaired": 0, "skipped": 0, "bytes_verified": 0,
               "unhealthy_ids": [], "unrepairable": [], "interrupted": False}
    for obj in engine.list_objects():
        if should_stop is not None and should_stop():
            summary["interrupted"] = True
            break
        oid = obj["id"]
        if obj["state"] == "PREPARING":
            summary["skipped"] += 1
            continue
        info = _check_object(engine, oid)
        if info is None:  # deleted while the scrub was running
            summary["skipped"] += 1
            continue
        summary["objects_checked"] += 1
        summary["bytes_verified"] += info["size"] * info["replicas"]
        if info["healthy"]:
            summary["healthy"] += 1
            continue
        summary["unhealthy"] += 1
        summary["unhealthy_ids"].append(oid)
        if not auto_repair:
            continue
        try:
            maintenance.repair(engine, oid)
        except KeyError:
            summary["skipped"] += 1
            continue
        except (StorageError, OSError) as exc:
            summary["unrepairable"].append({"object_id": oid, "error": str(exc)})
            continue
        again = _check_object(engine, oid)
        if again and again["healthy"]:
            summary["repaired"] += 1
        else:
            summary["unrepairable"].append({"object_id": oid,
                                            "error": "Repair did not restore all expected copies."})
    summary["finished"] = time.time()
    summary["duration_seconds"] = round(summary["finished"] - started, 3)
    engine.audit.append({"action": "scrub_completed", "objects_checked": summary["objects_checked"],
                         "unhealthy": summary["unhealthy"], "repaired": summary["repaired"],
                         "unrepairable": len(summary["unrepairable"]), "auto_repair": bool(auto_repair)})
    return summary


class Scrubber:
    """Runs scrubs on demand (in the background) and, optionally, on a fixed interval."""

    def __init__(self, engine: StorageEngine, interval_seconds: float = 0.0, auto_repair: bool = False):
        self.engine = engine
        self.interval_seconds = float(interval_seconds or 0)
        self.auto_repair = bool(auto_repair)
        self._run_lock = threading.Lock()
        self._state = threading.Lock()
        self._stop = threading.Event()
        self._loop_thread = None
        self._job_thread = None
        self._running = False
        self._last_result = None
        self._last_error = None
        self._last_started = None
        self._last_finished = None

    def _begin(self):
        with self._state:
            self._running = True
            self._last_started = time.time()
            self._last_error = None

    def _execute(self, repair: bool):
        """Runs a scrub; the caller already holds _run_lock and called _begin()."""
        try:
            result = scrub_all(self.engine, auto_repair=repair, should_stop=self._stop.is_set)
            with self._state:
                self._last_result = result
            return result
        except Exception as exc:
            with self._state:
                self._last_error = str(exc)
            raise
        finally:
            with self._state:
                self._running = False
                self._last_finished = time.time()
            self._run_lock.release()

    def run_once(self, auto_repair=None) -> dict:
        if not self._run_lock.acquire(blocking=False):
            raise ScrubBusy("A scrub is already running.")
        self._begin()
        return self._execute(self.auto_repair if auto_repair is None else bool(auto_repair))

    def trigger(self, auto_repair=None) -> bool:
        """Start a background scrub. Returns False when one is already running."""
        if not self._run_lock.acquire(blocking=False):
            return False
        self._begin()
        repair = self.auto_repair if auto_repair is None else bool(auto_repair)

        def job():
            try:
                self._execute(repair)
            except Exception:
                pass  # recorded in last_error

        self._job_thread = threading.Thread(target=job, name="jpusd-scrub", daemon=True)
        self._job_thread.start()
        return True

    def wait(self, timeout=None) -> None:
        thread = self._job_thread
        if thread is not None:
            thread.join(timeout)

    def start(self) -> bool:
        if self.interval_seconds <= 0 or (self._loop_thread and self._loop_thread.is_alive()):
            return False
        self._stop.clear()
        self._loop_thread = threading.Thread(target=self._loop, name="jpusd-scrubber", daemon=True)
        self._loop_thread.start()
        return True

    def _loop(self):
        while not self._stop.wait(self.interval_seconds):
            try:
                self.run_once()
            except ScrubBusy:
                pass
            except Exception:
                pass  # recorded in last_error; try again next interval

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        for thread in (self._loop_thread, self._job_thread):
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout)

    def status(self) -> dict:
        with self._state:
            return {"running": self._running, "auto_repair": self.auto_repair,
                    "interval_seconds": self.interval_seconds, "last_started": self._last_started,
                    "last_finished": self._last_finished, "last_result": self._last_result,
                    "last_error": self._last_error}

"""Run capacity tests in the background so the console stays responsive."""
from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path

from . import capacity_test

GIB = 1 << 30
RESERVE = 5 * GIB  # kept free on the system volume and the service's own volume


class CapacityJobs:
    def __init__(self, service_root):
        self.service_root = Path(service_root)
        self.lock = threading.Lock()
        self.jobs: dict[str, dict] = {}

    def _target(self, path) -> Path:
        if not isinstance(path, str) or not Path(path).is_absolute():
            raise ValueError("A full (absolute) drive or folder path is required.")
        root = Path(path).resolve()
        if not root.is_dir():
            raise ValueError("That drive or folder does not exist.")
        return root

    def _protected(self, root: Path) -> bool:
        system = os.environ.get("SystemDrive", "") + os.sep
        devices = {os.stat(p).st_dev for p in (self.service_root, system) if os.path.isdir(p)}
        return os.stat(root).st_dev in devices

    def status(self) -> dict:
        with self.lock:
            return {"jobs": [{k: v for k, v in job.items() if k not in ("cancel", "thread")}
                             for job in self.jobs.values()]}

    def _launch(self, root: Path, stage: str, work) -> dict:
        key = str(root)
        with self.lock:
            current = self.jobs.get(key)
            if current and current["thread"].is_alive():
                raise RuntimeError("A test is already running on that path.")
            job = {"path": key, "stage": stage, "done_bytes": 0, "target_bytes": 0,
                   "write": None, "result": None, "error": None, "cancel": threading.Event()}

            def run():
                try:
                    work(job)
                    job["stage"] = "finished"
                except Exception as exc:  # reported to the operator, never lost
                    job["error"], job["stage"] = str(exc), "failed"

            job["thread"] = threading.Thread(target=run, daemon=True)
            self.jobs[key] = job
            job["thread"].start()
        return {"path": key, "stage": stage}

    def _verify(self, root, job):
        job.update(stage="verifying", done_bytes=0,
                   target_bytes=capacity_test.read_manifest(root).get("written_bytes", 0))
        expect = job["write"]["written_bytes"] if job["write"] else None
        job["result"] = capacity_test.verify(root, expect, progress=lambda n: job.update(done_bytes=n),
                                             cancel=job["cancel"], manifest=job["write"])

    def start(self, path, limit_gb=None) -> dict:
        root = self._target(path)
        limit = None
        if limit_gb not in (None, ""):
            limit = int(float(limit_gb) * GIB)
            if limit <= 0:
                raise ValueError("The size limit must be greater than zero.")
        free = shutil.disk_usage(root).free
        if self._protected(root) and (limit is None or free - limit < RESERVE):
            raise ValueError("This is the system or service volume. Set a size limit that leaves 5 GB free.")
        if (root / capacity_test.FOLDER).exists():
            raise ValueError("Test files already exist here. Verify them or clean them up first.")

        def work(job):
            job["target_bytes"] = free if limit is None else min(limit, free)
            job["write"] = capacity_test.write(root, limit, progress=lambda n: job.update(done_bytes=n),
                                               cancel=job["cancel"])
            if job["write"]["stopped"] != "cancelled":
                self._verify(root, job)

        return self._launch(root, "writing", work)

    def verify(self, path) -> dict:
        root = self._target(path)
        return self._launch(root, "verifying", lambda job: self._verify(root, job))

    def cancel(self, path) -> dict:
        root = self._target(path)
        with self.lock:
            job = self.jobs.get(str(root))
        if not job or not job["thread"].is_alive():
            raise ValueError("No test is running on that path.")
        job["cancel"].set()
        return {"cancelling": str(root)}

    def clean(self, path) -> dict:
        root = self._target(path)
        with self.lock:
            job = self.jobs.get(str(root))
            if job and job["thread"].is_alive():
                raise RuntimeError("Cancel the running test first.")
            self.jobs.pop(str(root), None)
            return capacity_test.clean(root)

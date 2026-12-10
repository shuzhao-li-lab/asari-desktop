"""Job store and runner.

Replaces the web stack's PostgreSQL `process_request` table, Celery task and
resource limiter with SQLite and one background thread: jobs run one at a
time, each as a child process (see worker.py), so they can be cancelled and
cannot take the server down.
"""

import json
import logging
import os
import queue
import re
import secrets
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from asari_desktop.preview import write_preview

log = logging.getLogger(__name__)

# Mirrors app/entity/enum.py TaskStatus, minus the upload steps.
QUEUED, PROCESSING, COMPLETED, ERROR, CANCELLED = (
    "QUEUED", "PROCESSING", "COMPLETED", "ERROR", "CANCELLED")
TERMINAL = {COMPLETED, ERROR, CANCELLED}

COLUMNS = ("id", "name", "status", "message", "params", "input_dir", "output_dir",
           "project_dir", "n_files", "created", "started", "finished")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def list_mzml(folder: str) -> list[str]:
    try:
        return sorted(e.name for e in os.scandir(folder)
                      if e.is_file() and e.name.lower().endswith(".mzml"))
    except OSError:
        return []


def safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_.") or "asari_project"


def worker_command(args: list[str]) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--worker", *args]
    return [sys.executable, "-m", "asari_desktop", "--worker", *args]


def asari_args(params: dict, input_dir: str, output_dir: str, project: str) -> list[str]:
    """Same options as all-in-one-staging/app/tasks/asari/process_task.py."""
    args = [
        "process",
        "--mode", "pos" if params["ion_mode"] == "positive" else "neg",
        "--ppm", str(int(round(params["ppm"]))),
        "--input", input_dir,
        "--output", output_dir,
        "--project", project,
    ]
    if params["instrument_type"] != "Orbitrap":   # TOF settings used by asari.app
        args += ["--min_peak_height", "1000",
                 "--cal_min_peak_height", "30000",
                 "--min_intensity_threshold", "500"]
    if params.get("cores"):
        args += ["--multicores", str(int(params["cores"]))]
    if params.get("diagnosis", True):
        args += ["--diagnosis", "True"]          # writes cmap.pickle for the RT plot
    return args


class JobStore:
    def __init__(self, db_path: Path):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, name TEXT, status TEXT,"
            " message TEXT, params TEXT, input_dir TEXT, output_dir TEXT, project_dir TEXT,"
            " n_files INTEGER, created TEXT, started TEXT, finished TEXT)")
        self._db.commit()

    @staticmethod
    def _row(r):
        if r is None:
            return None
        d = dict(r)
        d["params"] = json.loads(d["params"] or "{}")
        return d

    def insert(self, job: dict):
        job = {**job, "params": json.dumps(job["params"])}
        with self._lock:
            self._db.execute(
                f"INSERT INTO jobs ({','.join(COLUMNS)}) VALUES ({','.join('?' * len(COLUMNS))})",
                [job.get(c) for c in COLUMNS])
            self._db.commit()

    def update(self, job_id: str, **fields):
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            self._db.execute(f"UPDATE jobs SET {sets} WHERE id = ?", [*fields.values(), job_id])
            self._db.commit()

    def get(self, job_id: str):
        with self._lock:
            return self._row(self._db.execute("SELECT * FROM jobs WHERE id = ?", [job_id]).fetchone())

    def all(self):
        with self._lock:
            rows = self._db.execute("SELECT * FROM jobs ORDER BY created DESC").fetchall()
        return [self._row(r) for r in rows]

    def delete(self, job_id: str):
        with self._lock:
            self._db.execute("DELETE FROM jobs WHERE id = ?", [job_id])
            self._db.commit()


class JobManager:
    def __init__(self, store: JobStore, data_dir: Path):
        self.store = store
        self.data_dir = data_dir
        self._queue: queue.Queue = queue.Queue()
        self._proc: subprocess.Popen | None = None
        self._current: str | None = None
        self._cancelled: set[str] = set()
        self._stopping = False

        for job in store.all():                 # recover after a restart
            if job["status"] == PROCESSING:
                store.update(job["id"], status=ERROR, finished=now(),
                             message="Interrupted: the app was closed while processing.")
            elif job["status"] == QUEUED:
                self._queue.put(job["id"])

        threading.Thread(target=self._loop, name="job-runner", daemon=True).start()

    # ---- paths
    def log_path(self, job_id: str) -> Path:
        return self.data_dir / "logs" / f"{job_id}.log"

    def preview_path(self, job_id: str) -> Path:
        return self.data_dir / "previews" / f"{job_id}.json"

    # ---- API
    def submit(self, params: dict, input_dir: str, output_dir: str, name: str) -> dict:
        files = list_mzml(input_dir)
        if not files:
            raise ValueError(f"No .mzML files found in {input_dir}")
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        job = {
            "id": secrets.token_hex(8), "name": safe_name(name), "status": QUEUED,
            "message": "Waiting to start", "params": params,
            "input_dir": input_dir, "output_dir": output_dir, "project_dir": None,
            "n_files": len(files), "created": now(),
        }
        self.store.insert(job)
        self._queue.put(job["id"])
        return self.store.get(job["id"])

    def cancel(self, job_id: str):
        job = self.store.get(job_id)
        if not job or job["status"] in TERMINAL:
            return
        self._cancelled.add(job_id)
        if job_id == self._current and self._proc:
            _kill_tree(self._proc)
        else:
            self.store.update(job_id, status=CANCELLED, message="Cancelled", finished=now())

    def delete(self, job_id: str, delete_results: bool):
        job = self.store.get(job_id)
        if not job:
            return
        self.cancel(job_id)
        for _ in range(50):                      # let a running job wind down
            if self._current != job_id:
                break
            time.sleep(0.1)
        job = self.store.get(job_id) or job      # project_dir may have been set meanwhile
        for p in (self.log_path(job_id), self.preview_path(job_id)):
            try:
                p.unlink(missing_ok=True)
            except OSError:                       # Windows: still open elsewhere
                log.warning("could not delete %s", p)
        if delete_results and job["project_dir"] and Path(job["project_dir"]).is_dir():
            shutil.rmtree(job["project_dir"], ignore_errors=True)
        self.store.delete(job_id)

    def shutdown(self):
        self._stopping = True
        if self._proc and self._proc.poll() is None:
            _kill_tree(self._proc)

    # ---- runner
    def _loop(self):
        while not self._stopping:
            job_id = self._queue.get()
            job = self.store.get(job_id)
            if not job or job["status"] != QUEUED or job_id in self._cancelled:
                continue
            self._current = job_id
            try:
                self._run(job)
            except Exception as e:                # never let the runner thread die
                log.exception("job %s failed", job_id)
                self.store.update(job_id, status=ERROR, message=str(e), finished=now())
            finally:
                self._current, self._proc = None, None

    def _run(self, job: dict):
        job_id, out_dir = job["id"], job["output_dir"]
        before = set(os.listdir(out_dir))
        args = asari_args(job["params"], job["input_dir"], out_dir, job["name"])
        cmd = worker_command(args)
        self.store.update(job_id, status=PROCESSING, started=now(),
                          message=f"Processing {job['n_files']} files")

        kwargs = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = (subprocess.CREATE_NEW_PROCESS_GROUP
                                       | subprocess.CREATE_NO_WINDOW)
        else:
            kwargs["start_new_session"] = True    # own process group, for cancel

        env = {**os.environ, "PYTHONUNBUFFERED": "1", "ASARI_DESKTOP_WORKER": "1",
               "ASARI_DESKTOP_LOG": str(self.log_path(job_id))}
        if not getattr(sys, "frozen", False):     # dev: make the package importable from cwd=out_dir
            pkg_root = str(Path(__file__).resolve().parent.parent)
            env["PYTHONPATH"] = os.pathsep.join(filter(None, [pkg_root, env.get("PYTHONPATH")]))

        with open(self.log_path(job_id), "w", encoding="utf-8") as logf:
            logf.write("$ asari " + " ".join(args) + "\n\n")
            logf.flush()
            self._proc = subprocess.Popen(
                cmd, stdout=logf, stderr=subprocess.STDOUT, cwd=out_dir, env=env, **kwargs)
            rc = self._proc.wait()

        # The folder asari created, even if partial, so Delete can remove it.
        new = [p for p in (Path(out_dir) / d for d in set(os.listdir(out_dir)) - before) if p.is_dir()]
        project = max(new, key=lambda p: p.stat().st_mtime) if new else None
        if project:
            self.store.update(job_id, project_dir=str(project))

        if job_id in self._cancelled:
            self.store.update(job_id, status=CANCELLED, message="Cancelled", finished=now())
            return
        if rc != 0:
            self.store.update(job_id, status=ERROR, finished=now(),
                              message=f"asari exited with code {rc}; see the log")
            return

        if not project or not (project / "Feature_table.tsv").exists():
            self.store.update(job_id, status=ERROR, finished=now(),
                              message="asari finished but no Feature_table.tsv was found")
            return
        project_dir = str(project)

        try:
            preview = write_preview(project_dir, self.preview_path(job_id))
            msg = f"{preview['n_features']:,} features"
        except Exception as e:
            log.exception("preview failed")
            msg = f"Completed; preview unavailable ({e})"
        self.store.update(job_id, status=COMPLETED, message=msg, finished=now())


def _kill_tree(proc: subprocess.Popen):
    """Stop asari and its multiprocessing children."""
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass

"""Job store and runner.

SQLite and one background thread: jobs run one at a time, each as a child
process (see worker.py), so they can be cancelled and cannot take the server
down.

A job is any asari subcommand (process, deconvolute, annotate, join, peek)
with a workflow; command.py builds its command line and parameter file.
"""

import glob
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

COLUMNS = {   # name: SQL type; new columns are added to older databases
    "id": "TEXT PRIMARY KEY", "name": "TEXT", "status": "TEXT", "message": "TEXT",
    "params": "TEXT", "input_dir": "TEXT", "output_dir": "TEXT", "project_dir": "TEXT",
    "n_files": "INTEGER", "created": "TEXT", "started": "TEXT", "finished": "TEXT",
    "subcommand": "TEXT", "workflow": "TEXT", "inputs": "TEXT", "files": "TEXT",
    "command": "TEXT", "outputs": "TEXT", "warnings": "INTEGER",
}
JSON_COLUMNS = ("params", "inputs", "files", "outputs")

# What a result folder contains, for chaining runs in the UI.
OUTPUT_KINDS = {
    "feature_table": ["Feature_table.tsv"],
    "ms2_spectra": ["ms2_spectra.json", "ms2_spectra.msp"],
    "khipus": ["*_list_khipus.json"],
    "pseudospectra": ["*_denovo_pseudospectra.json"],
    "annotation": ["Annotated_features_*.json", "Annotated_pseudospectra_*.json",
                   "*_MS2_annotation.json"],
    "join": ["asari_join_result.tsv", "join_rtmz_record.tsv"],
}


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


def detect_outputs(folder: str | None) -> list[str]:
    if not folder or not os.path.isdir(folder):
        return []
    return [kind for kind, patterns in OUTPUT_KINDS.items()
            if any(glob.glob(os.path.join(folder, p)) for p in patterns)]


def worker_command(args: list[str]) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--worker", *args]
    return [sys.executable, "-m", "asari_desktop", "--worker", *args]


class JobStore:
    def __init__(self, db_path: Path):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        cols = ", ".join(f"{k} {t}" for k, t in COLUMNS.items())
        self._db.execute(f"CREATE TABLE IF NOT EXISTS jobs ({cols})")
        have = {r["name"] for r in self._db.execute("PRAGMA table_info(jobs)")}
        for k, t in COLUMNS.items():
            if k not in have:
                self._db.execute(f"ALTER TABLE jobs ADD COLUMN {k} {t}")
        self._db.commit()

    @staticmethod
    def _row(r):
        if r is None:
            return None
        d = dict(r)
        for c in JSON_COLUMNS:
            d[c] = json.loads(d[c]) if d.get(c) else None
        if not d.get("subcommand"):        # runs from app version 0.1
            d["subcommand"], d["workflow"] = "process", "LC"
            d["inputs"] = [d["input_dir"]]
            old = d["params"] or {}
            d["params"] = {"mode": "pos" if old.get("ion_mode") == "positive" else "neg",
                           "mz_tolerance_ppm": int(old.get("ppm", 5)),
                           "diagnosis": bool(old.get("diagnosis", True))}
            if old.get("instrument_type") == "TOF":
                d["params"].update(min_peak_height=1000, cal_min_peak_height=30000,
                                   min_intensity_threshold=500)
            if old.get("cores"):
                d["params"]["multicores"] = old["cores"]
            if d["project_dir"]:
                d["outputs"] = detect_outputs(d["project_dir"])
        return d

    def insert(self, job: dict):
        job = {k: (json.dumps(v) if k in JSON_COLUMNS and v is not None else v)
               for k, v in job.items()}
        keys = [k for k in COLUMNS if k in job]
        with self._lock:
            self._db.execute(
                f"INSERT INTO jobs ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})",
                [job[k] for k in keys])
            self._db.commit()

    def update(self, job_id: str, **fields):
        fields = {k: (json.dumps(v) if k in JSON_COLUMNS and v is not None else v)
                  for k, v in fields.items()}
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
    def job_dir(self, job_id: str) -> Path:
        return self.data_dir / "jobs" / job_id

    def log_path(self, job_id: str) -> Path:
        return self.data_dir / "logs" / f"{job_id}.log"

    def preview_path(self, job_id: str) -> Path:
        return self.data_dir / "previews" / f"{job_id}.json"

    # ---- API
    def plan(self, req: dict, job_id: str = "preview") -> dict:
        """Build (and validate) the asari command for a request, without queueing it."""
        from asari_desktop.command import build
        req = {**req, "name": safe_name(req.get("name") or "asari_project")}
        return build(self.job_dir(job_id), req)

    def submit(self, req: dict) -> dict:
        job_id = secrets.token_hex(8)
        name = safe_name(req.get("name") or "asari_project")
        try:
            plan = self.plan({**req, "name": name}, job_id)
        except Exception:
            shutil.rmtree(self.job_dir(job_id), ignore_errors=True)
            raise
        Path(req["output_dir"]).expanduser().mkdir(parents=True, exist_ok=True)
        job = {
            "id": job_id, "name": name, "status": QUEUED, "message": "Waiting to start",
            "subcommand": req["subcommand"], "workflow": plan["workflow"],
            "params": plan["values"], "inputs": req["inputs"], "files": req.get("files"),
            "input_dir": req["inputs"][0], "output_dir": str(Path(req["output_dir"]).expanduser()),
            "project_dir": None, "n_files": plan["n_inputs"], "created": now(),
            "command": json.dumps(plan["args"]),
        }
        self.store.insert(job)
        self._queue.put(job_id)
        return self.store.get(job_id)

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
        shutil.rmtree(self.job_dir(job_id), ignore_errors=True)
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
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        before = set(os.listdir(out_dir))
        args = json.loads(job["command"])
        noun = "files" if job["subcommand"] == "process" else "inputs"
        self.store.update(job_id, status=PROCESSING, started=now(),
                          message=f"Running {job['subcommand']} on {job['n_files']} {noun}")

        kwargs = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = (subprocess.CREATE_NEW_PROCESS_GROUP
                                       | subprocess.CREATE_NO_WINDOW)
        else:
            kwargs["start_new_session"] = True    # own process group, for cancel

        env = {**os.environ, "PYTHONUNBUFFERED": "1", "ASARI_DESKTOP_WORKER": "1",
               "ASARI_DESKTOP_LOG": str(self.log_path(job_id))}
        adducts = self.job_dir(job_id) / "adducts.tsv"
        if adducts.exists():
            env["ASARI_DESKTOP_ADDUCTS"] = str(adducts)
        if not getattr(sys, "frozen", False):     # dev: make the package importable from cwd=out_dir
            pkg_root = str(Path(__file__).resolve().parent.parent)
            env["PYTHONPATH"] = os.pathsep.join(filter(None, [pkg_root, env.get("PYTHONPATH")]))

        with open(self.log_path(job_id), "w", encoding="utf-8") as logf:
            logf.write("$ asari " + " ".join(args) + "\n\n")
            logf.flush()
            self._proc = subprocess.Popen(
                worker_command(args), stdout=logf, stderr=subprocess.STDOUT, cwd=out_dir,
                env=env, **kwargs)
            rc = self._proc.wait()

        # The folder asari created, even if partial, so Delete can remove it.
        new = [p for p in (Path(out_dir) / d for d in set(os.listdir(out_dir)) - before) if p.is_dir()]
        project = max(new, key=lambda p: p.stat().st_mtime) if new else None
        if project:
            self.store.update(job_id, project_dir=str(project))

        if job_id in self._cancelled:
            self.store.update(job_id, status=CANCELLED, message="Cancelled", finished=now())
            return

        log_text = self.log_path(job_id).read_text(encoding="utf-8", errors="replace")
        if rc != 0:
            last = [l for l in log_text.strip().splitlines() if l.strip()][-1:] or [""]
            self.store.update(job_id, status=ERROR, finished=now(),
                              message=f"asari exited with code {rc}: {last[0][:300]}")
            return

        # asari skips unreadable files and carries on: surface it.
        dropped = len(re.findall(r"^Failed to extract", log_text, re.M))
        outputs = detect_outputs(str(project) if project else None)
        msg = "Completed"
        has_table = "feature_table" in outputs or (
            "join" in outputs and os.path.exists(os.path.join(str(project), "asari_join_result.tsv")))
        if has_table and job["subcommand"] in ("process", "join"):
            try:
                preview = write_preview(str(project), self.preview_path(job_id))
                msg = f"{preview['n_features']:,} features, {len(preview['samples'])} samples"
            except Exception as e:
                log.exception("preview failed")
                msg = f"Completed; preview unavailable ({e})"
        elif job["subcommand"] == "peek":
            msg = "Completed; see the log for statistics"
        elif not outputs:
            # asari sometimes stops early with a note but exit code 0: show that note.
            lines = [l.strip() for l in log_text.splitlines() if l.strip()]
            last = lines[-1] if lines else ""
            msg = f"Completed without result files: {last[:300]}"
        if dropped:
            msg += f" — {dropped} file(s) could not be read and were left out (see log)"
        warnings = dropped or (0 if outputs or job["subcommand"] == "peek" else 1)
        self.store.update(job_id, status=COMPLETED, message=msg, finished=now(),
                          outputs=outputs, warnings=warnings)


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

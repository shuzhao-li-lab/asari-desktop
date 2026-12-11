"""Local HTTP API and static UI.

    GET  /api/adducts/default.tsv  asari's adduct lists, as a template for a user adduct table
    GET  /api/schema               subcommands, workflows, parameters (from installed asari)
    POST /api/plan                 validate a run request; returns the asari command and YAML
    POST /api/jobs                 queue a run (any subcommand)
    GET  /api/jobs[/{id}]          runs
    GET  /api/jobs/{id}/events     live log and status (server-sent events)
    GET  /api/jobs/{id}/preview    dashboard data for a feature table
    GET  /api/jobs/{id}/files      files in the result folder
    GET  /api/jobs/{id}/file       preview of one result file (table or text)
    POST /api/jobs/{id}/cancel | reveal ;  DELETE /api/jobs/{id}
    GET  /api/scan                 mzML files in a folder
    POST /api/pick                 native file / folder dialog
"""

import asyncio
import csv
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse, PlainTextResponse,
                               RedirectResponse, StreamingResponse)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from asari_desktop import __version__, paths
from asari_desktop.jobs import TERMINAL, JobManager, list_mzml

COOKIE = "asari_desktop_session"
LOCAL_HOSTS = {"127.0.0.1", "localhost"}
TEXT_TYPES = {".txt", ".json", ".msp", ".mgf", ".log", ".yaml", ".yml", ".md", ".csv", ".tsv"}


class RunIn(BaseModel):
    subcommand: Literal["process", "deconvolute", "annotate", "join", "peek"]
    workflow: str | None = None
    inputs: list[str] = Field(min_length=1)
    files: list[str] | None = None            # process: subset of the folder's mzML files
    output_dir: str | None = None
    name: str | None = None
    values: dict[str, Any] = {}


class PickIn(BaseModel):
    kind: Literal["dir", "file", "files"] = "dir"
    prompt: str = "Select"
    types: list[str] = []


def create_app(manager: JobManager, token: str, on_quit) -> FastAPI:
    app = FastAPI(title="Asari Desktop", version=__version__,
                  docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")

    # ---------------------------------------------------------------- security
    # Any web page the user visits can send requests to 127.0.0.1, so:
    # - check Host (blocks DNS rebinding),
    # - require a per-launch secret, exchanged once from the launch URL for a
    #   SameSite=Strict cookie (other sites' requests do not carry it),
    # - reject state-changing requests from foreign origins.
    @app.middleware("http")
    async def guard(request: Request, call_next):
        host = (request.headers.get("host") or "").rsplit(":", 1)[0]
        if host not in LOCAL_HOSTS:
            return PlainTextResponse("Forbidden host", status_code=403)

        if request.url.path == "/" and "token" in request.query_params:
            if not secrets.compare_digest(request.query_params["token"], token):
                return PlainTextResponse("Invalid token", status_code=403)
            resp = RedirectResponse("/", status_code=303)
            resp.set_cookie(COOKIE, token, httponly=True, samesite="strict")
            return resp

        if not secrets.compare_digest(request.cookies.get(COOKIE, ""), token):
            if request.url.path.startswith("/api/"):
                return JSONResponse({"detail": "Not authorized"}, status_code=401)
            return HTMLResponse(
                "<p style='font:16px system-ui;margin:3em'>This session has expired. "
                "Open Asari Desktop again from its menu-bar / tray icon.</p>", status_code=401)

        if request.method not in ("GET", "HEAD"):
            origin = request.headers.get("origin")
            if origin and urlparse(origin).hostname not in LOCAL_HOSTS:
                return JSONResponse({"detail": "Cross-origin request"}, status_code=403)

        response = await call_next(request)
        if not request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-cache"   # revalidate UI files after app updates
        return response

    # ---------------------------------------------------------------- app info
    @app.get("/api/info")
    def info():
        import asari
        import khipu
        return {
            "version": __version__,
            "asari_version": asari.__version__,
            "khipu_version": getattr(khipu, "__version__", "?"),
            "cpu_count": os.cpu_count(),
            "default_output_dir": str(paths.default_results_dir()),
            "platform": sys.platform,
        }

    @app.get("/api/schema")
    def schema():
        from asari_desktop.schema import get_schema
        return get_schema()

    @app.get("/api/adducts/default.tsv", response_class=PlainTextResponse)
    def default_adducts():
        """asari's adduct lists as an editable table, a starting point for a user table."""
        from asari_desktop.adducts import default_tsv
        return PlainTextResponse(default_tsv(), media_type="text/tab-separated-values",
                                 headers={"Content-Disposition": 'attachment; filename="asari_adducts.tsv"'})

    @app.get("/api/ping")
    def ping():
        return {"ok": True}

    @app.post("/api/quit")
    def quit_app():
        on_quit()
        return {"ok": True}

    # ---------------------------------------------------------------- files on disk
    @app.get("/api/scan")
    def scan(path: str):
        p = Path(path).expanduser()
        if not p.is_dir():
            return {"path": str(p), "exists": False, "n_mzml": 0, "files": [], "size_mb": 0}
        files = list_mzml(str(p))
        size = sum((p / f).stat().st_size for f in files)
        return {"path": str(p), "exists": True, "n_mzml": len(files),
                "files": files[:5000], "size_mb": round(size / 2**20, 1)}

    @app.post("/api/pick")
    async def pick(body: PickIn):
        result = await asyncio.to_thread(native_dialog, body.kind, body.prompt, body.types)
        return {"paths": result}

    # ---------------------------------------------------------------- runs
    def get_job(job_id: str) -> dict:
        job = manager.store.get(job_id)
        if not job:
            raise HTTPException(404, "Run not found")
        return job

    def request_dict(body: RunIn) -> dict:
        d = body.model_dump()
        d["output_dir"] = str(Path(body.output_dir or paths.default_results_dir()).expanduser())
        d["name"] = body.name or Path(body.inputs[0].rstrip("/\\")).stem or "asari_project"
        return d

    @app.post("/api/plan")
    def plan(body: RunIn):
        from asari_desktop.command import RequestError
        try:
            p = manager.plan(request_dict(body))
            return {"ok": True, "command": p["command"], "yaml": p["yaml"],
                    "n_inputs": p["n_inputs"], "notes": p["notes"]}
        except RequestError as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/jobs")
    def list_jobs():
        return manager.store.all()

    @app.post("/api/jobs", status_code=201)
    def create_job(body: RunIn):
        from asari_desktop.command import RequestError
        try:
            return manager.submit(request_dict(body))
        except RequestError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/jobs/{job_id}")
    def job_detail(job_id: str):
        return get_job(job_id)

    @app.get("/api/jobs/{job_id}/parameters", response_class=PlainTextResponse)
    def job_parameters(job_id: str):
        get_job(job_id)
        p = manager.job_dir(job_id) / "parameters.yaml"
        return p.read_text() if p.exists() else ""

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str):
        get_job(job_id)
        manager.cancel(job_id)
        return manager.store.get(job_id)

    @app.delete("/api/jobs/{job_id}")
    async def delete_job(job_id: str, delete_results: bool = False):
        get_job(job_id)
        await asyncio.to_thread(manager.delete, job_id, delete_results)
        return {"ok": True}

    @app.get("/api/jobs/{job_id}/log", response_class=PlainTextResponse)
    def job_log(job_id: str):
        get_job(job_id)
        p = manager.log_path(job_id)
        return p.read_text(errors="replace") if p.exists() else ""

    @app.get("/api/jobs/{job_id}/events")
    async def job_events(job_id: str, request: Request):
        """Server-sent events: `log` chunks as asari writes them, then `status`."""
        get_job(job_id)

        async def stream():
            pos, last_status = 0, None
            while not await request.is_disconnected():
                job = manager.store.get(job_id)
                if job is None:
                    break
                p, chunk = manager.log_path(job_id), ""
                if p.exists():
                    with open(p, encoding="utf-8", errors="replace") as f:
                        f.seek(pos)
                        chunk = f.read()
                        pos = f.tell()
                    if chunk:
                        yield f"event: log\ndata: {json.dumps(chunk)}\n\n"
                if job["status"] != last_status:
                    last_status = job["status"]
                    yield f"event: status\ndata: {json.dumps(job)}\n\n"
                if job["status"] in TERMINAL and not chunk:
                    break
                await asyncio.sleep(0.5)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})

    @app.get("/api/jobs/{job_id}/preview")
    def job_preview(job_id: str):
        get_job(job_id)
        p = manager.preview_path(job_id)
        if not p.exists():
            raise HTTPException(409, "No preview for this run")
        return FileResponse(p, media_type="application/json")

    def result_path(job: dict, rel: str = "") -> Path:
        if not job.get("project_dir"):
            raise HTTPException(404, "This run has no result folder")
        root = Path(job["project_dir"]).resolve()
        p = (root / rel).resolve()
        if p != root and root not in p.parents:          # stay inside the result folder
            raise HTTPException(403, "Outside the result folder")
        if not p.exists():
            raise HTTPException(404, "Not found")
        return p

    @app.get("/api/jobs/{job_id}/files")
    def job_files(job_id: str):
        root = result_path(get_job(job_id))
        out = []
        for dirpath, dirnames, filenames in os.walk(root):
            depth = Path(dirpath).relative_to(root).parts
            if len(depth) >= 3:
                dirnames[:] = []
            for f in sorted(filenames):
                if f.startswith("."):
                    continue
                full = Path(dirpath) / f
                out.append({"path": str(full.relative_to(root)), "size": full.stat().st_size})
                if len(out) >= 500:
                    return {"root": str(root), "files": out, "truncated": True}
        return {"root": str(root), "files": out, "truncated": False}

    @app.get("/api/jobs/{job_id}/file")
    def job_file(job_id: str, path: str, rows: int = 200):
        p = result_path(get_job(job_id), path)
        if p.is_dir():
            raise HTTPException(400, "A folder")
        ext = p.suffix.lower()
        if ext in (".tsv", ".csv"):
            delim = "\t" if ext == ".tsv" else ","
            with open(p, newline="", encoding="utf-8", errors="replace") as f:
                reader = csv.reader(f, delimiter=delim)
                header = next(reader, [])
                body = []
                total = 0
                for row in reader:
                    total += 1
                    if len(body) < rows:
                        body.append(row)
            return {"type": "table", "columns": header, "rows": body, "total_rows": total}
        if ext in TEXT_TYPES or p.name == "README.txt":
            limit = 200_000
            with open(p, encoding="utf-8", errors="replace") as f:
                text = f.read(limit + 1)
            return {"type": "text", "text": text[:limit], "truncated": len(text) > limit}
        return {"type": "binary", "size": p.stat().st_size}

    @app.post("/api/jobs/{job_id}/reveal")
    def reveal_job(job_id: str, path: str = ""):
        job = get_job(job_id)
        if path:
            target = result_path(job, path)
        else:
            target = Path(job["project_dir"] or job["output_dir"])
        if not target.exists():
            raise HTTPException(404, f"Not found: {target}")
        paths.reveal(str(target if target.is_dir() else target.parent))
        return {"ok": True}

    # ---------------------------------------------------------------- UI
    app.mount("/", StaticFiles(directory=paths.ui_dir(), html=True), name="ui")
    return app


def _osa(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def native_dialog(kind: str, prompt: str, types: list[str]) -> list[str]:
    """OS file/folder picker, run by the server (browsers cannot give real paths)."""
    prompt = prompt[:120]
    types = [t.strip(".").lower() for t in types if t.strip(".").isalnum()][:10]
    try:
        if sys.platform == "darwin":
            if kind == "dir":
                script = f'POSIX path of (choose folder with prompt "{_osa(prompt)}")'
            else:
                of_type = (" of type {" + ", ".join(f'"{t}"' for t in types) + "}") if types else ""
                multi = " with multiple selections allowed" if kind == "files" else ""
                script = (f'set picked to (choose file with prompt "{_osa(prompt)}"{of_type}{multi})\n'
                          'if class of picked is list then\n'
                          '  set out to ""\n'
                          '  repeat with f in picked\n'
                          '    set out to out & POSIX path of f & linefeed\n'
                          '  end repeat\n'
                          '  return out\n'
                          'end if\n'
                          'return POSIX path of picked')
            r = subprocess.run(["osascript", "-e", "activate", "-e", script],
                               capture_output=True, text=True)
        elif sys.platform == "win32":
            if kind == "dir":
                ps = ("$d=New-Object System.Windows.Forms.FolderBrowserDialog;"
                      f"$d.Description='{prompt.replace(chr(39), '')}';"
                      "if($d.ShowDialog($f) -eq 'OK'){$d.SelectedPath}")
            else:
                filt = ";".join(f"*.{t}" for t in types) or "*.*"
                ps = ("$d=New-Object System.Windows.Forms.OpenFileDialog;"
                      f"$d.Title='{prompt.replace(chr(39), '')}';"
                      f"$d.Filter='Files ({filt})|{filt}|All files (*.*)|*.*';"
                      f"$d.Multiselect=${'true' if kind == 'files' else 'false'};"
                      "if($d.ShowDialog($f) -eq 'OK'){$d.FileNames -join \"`n\"}")
            ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                  "Add-Type -AssemblyName System.Windows.Forms;"
                  "$f=New-Object System.Windows.Forms.Form -Property @{TopMost=$true};" + ps)
            r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps],
                               capture_output=True, text=True, encoding="utf-8",
                               creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            cmd = ["zenity", "--file-selection", f"--title={prompt}", "--separator=\n"]
            if kind == "dir":
                cmd.append("--directory")
            if kind == "files":
                cmd.append("--multiple")
            r = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError:
        return []
    if r.returncode != 0:
        return []
    return [line.rstrip("/\\") or line for line in r.stdout.splitlines() if line.strip()]

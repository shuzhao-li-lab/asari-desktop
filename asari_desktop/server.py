"""Local HTTP API and static UI.

Endpoint map from the asari.app web API (all-in-one-staging, /asari/process_api):

    POST /req                      ->  POST /api/jobs          (params + local folder)
    POST /req/<token>/input_file   ->  (none: files are read in place, no upload)
    GET  /req/<token>/start        ->  (jobs start when submitted, one at a time)
    GET  /req/<token>              ->  GET  /api/jobs/{id}
    GET  /result/<token>           ->  GET  /api/jobs/{id}/events  (live log, SSE)
    GET  /result/<token>/preview   ->  GET  /api/jobs/{id}/preview
    GET  /result/<token>/download  ->  POST /api/jobs/{id}/reveal  (open the folder)
    DELETE /req/<token>            ->  DELETE /api/jobs/{id}
"""

import asyncio
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path
from typing import Literal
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


class JobIn(BaseModel):
    input_dir: str
    output_dir: str | None = None
    name: str | None = None
    ion_mode: Literal["positive", "negative"]
    ppm: float = Field(5, ge=1, le=100)
    instrument_type: Literal["Orbitrap", "TOF"] = "Orbitrap"
    cores: int | None = Field(None, ge=1)
    diagnosis: bool = True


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
        return {
            "version": __version__,
            "asari_version": asari.__version__,
            "cpu_count": os.cpu_count(),
            "default_output_dir": str(paths.default_results_dir()),
            "platform": sys.platform,
        }

    @app.get("/api/ping")
    def ping():
        return {"ok": True}

    @app.post("/api/quit")
    def quit_app():
        on_quit()
        return {"ok": True}

    # ---------------------------------------------------------------- folders
    @app.get("/api/scan")
    def scan(path: str):
        p = Path(path).expanduser()
        if not p.is_dir():
            return {"path": str(p), "exists": False, "n_mzml": 0, "files": [], "size_mb": 0}
        files = list_mzml(str(p))
        size = sum((p / f).stat().st_size for f in files)
        return {"path": str(p), "exists": True, "n_mzml": len(files),
                "files": files[:200], "size_mb": round(size / 2**20, 1)}

    @app.post("/api/pick-folder")
    async def pick_folder(purpose: Literal["input", "output"] = "input"):
        prompt = ("Select the folder of .mzML files" if purpose == "input"
                  else "Select where to save results")
        path = await asyncio.to_thread(native_folder_dialog, prompt)
        return {"path": path}

    # ---------------------------------------------------------------- jobs
    def get_job(job_id: str) -> dict:
        job = manager.store.get(job_id)
        if not job:
            raise HTTPException(404, "Job not found")
        return job

    @app.get("/api/jobs")
    def list_jobs():
        return manager.store.all()

    @app.post("/api/jobs", status_code=201)
    def create_job(body: JobIn):
        input_dir = str(Path(body.input_dir).expanduser())
        output_dir = str(Path(body.output_dir or paths.default_results_dir()).expanduser())
        params = body.model_dump(exclude={"input_dir", "output_dir", "name"})
        try:
            return manager.submit(params, input_dir, output_dir,
                                  body.name or Path(input_dir).name)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/jobs/{job_id}")
    def job_detail(job_id: str):
        return get_job(job_id)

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
            raise HTTPException(409, "No preview for this job")
        return FileResponse(p, media_type="application/json")

    @app.post("/api/jobs/{job_id}/reveal")
    def reveal_job(job_id: str):
        job = get_job(job_id)
        target = job["project_dir"] or job["output_dir"]
        if not Path(target).exists():
            raise HTTPException(404, f"Folder not found: {target}")
        paths.reveal(target)
        return {"ok": True}

    # ---------------------------------------------------------------- UI
    app.mount("/", StaticFiles(directory=paths.ui_dir(), html=True), name="ui")
    return app


def native_folder_dialog(prompt: str) -> str | None:
    """Show the OS folder picker from the server process (browsers cannot give real paths)."""
    try:
        if sys.platform == "darwin":
            script = f'POSIX path of (choose folder with prompt "{prompt}")'
            r = subprocess.run(["osascript", "-e", "activate", "-e", script],
                               capture_output=True, text=True)
        elif sys.platform == "win32":
            ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                  "Add-Type -AssemblyName System.Windows.Forms;"
                  "$d=New-Object System.Windows.Forms.FolderBrowserDialog;"
                  f"$d.Description='{prompt}';"
                  "$f=New-Object System.Windows.Forms.Form -Property @{TopMost=$true};"
                  "if($d.ShowDialog($f) -eq 'OK'){$d.SelectedPath}")
            r = subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps],
                               capture_output=True, text=True, encoding="utf-8",
                               creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            r = subprocess.run(["zenity", "--file-selection", "--directory", f"--title={prompt}"],
                               capture_output=True, text=True)
    except FileNotFoundError:
        return None
    path = r.stdout.strip()
    return (path.rstrip("/\\") or None) if r.returncode == 0 else None

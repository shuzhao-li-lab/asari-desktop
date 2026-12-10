"""End-to-end test of a built or installed Asari Desktop.

    python packaging/smoke_test.py <AsariDesktop executable> <folder of mzML files> [--tray]

Launches the app headless, checks the local security rules, processes the
folder, and requires that every mzML file made it into the feature table (a
dropped file is a silent failure in asari, see pymzml_patch.py). Then quits
the app and checks that it exits. Exit code 0 = pass.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

TIMEOUT_JOB = 900


def fail(msg):
    print(f"FAIL: {msg}")
    sys.exit(1)


class Client:
    def __init__(self, port, token):
        self.base = f"http://127.0.0.1:{port}"
        self.cookie = f"asari_desktop_session={token}"

    def req(self, path, method="GET", body=None, cookie=True, headers=None):
        h = {"Content-Type": "application/json", **(headers or {})}
        if cookie:
            h["Cookie"] = self.cookie
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.base + path, method=method, headers=h, data=data)
        try:
            with urllib.request.urlopen(r, timeout=60) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def json(self, path, **kw):
        status, body = self.req(path, **kw)
        if status >= 400:
            fail(f"{path} -> {status} {body[:300]!r}")
        return json.loads(body)


def main():
    exe, data = Path(sys.argv[1]), Path(sys.argv[2]).resolve()
    n_files = len([f for f in os.listdir(data) if f.lower().endswith(".mzml")])
    if not n_files:
        fail(f"no mzML files in {data}")

    # Isolated data folder: does not touch (or hand off to) a copy the user is running.
    data_dir = Path(tempfile.mkdtemp(prefix="asari-desktop-smoke-"))
    env = {**os.environ, "ASARI_DESKTOP_DATA_DIR": str(data_dir)}
    lock = data_dir / "instance.json"

    print(f"launching {exe} (data folder {data_dir})")
    t0 = time.time()
    tray = "--tray" in sys.argv          # also exercise the tray icon code path
    proc = subprocess.Popen([str(exe), "--no-browser"] + ([] if tray else ["--no-tray"]), env=env)
    while not lock.exists():
        if proc.poll() is not None:
            fail(f"app exited during startup with code {proc.returncode}")
        if time.time() - t0 > 120:
            fail("app did not start within 120 s")
        time.sleep(0.5)
    info = json.loads(lock.read_text())
    c = Client(info["port"], info["token"])
    for _ in range(120):
        try:
            if c.req("/api/ping")[0] == 200:
                break
        except OSError:
            pass
        time.sleep(0.5)
    print(f"started in {time.time() - t0:.1f} s on port {info['port']}")

    try:
        checks = {
            "no session -> 401": c.req("/api/info", cookie=False)[0] == 401,
            "foreign Host -> 403": c.req("/api/info", headers={"Host": "evil.example"})[0] == 403,
            "wrong token -> 403": c.req("/?token=wrong", cookie=False)[0] == 403,
            "cross-origin POST -> 403":
                c.req("/api/quit", "POST", headers={"Origin": "https://evil.example"})[0] == 403,
            "UI served": c.req("/")[0] == 200 and c.req("/vendor/plotly.min.js")[0] == 200,
        }
        for name, ok in checks.items():
            print(f"  {'ok ' if ok else 'BAD'} {name}")
        if not all(checks.values()):
            fail("security/UI checks")
        print("  info:", c.json("/api/info"))

        out = data_dir / "results"
        job = c.json("/api/jobs", method="POST", body={
            "input_dir": str(data), "output_dir": str(out), "name": "smoke",
            "ion_mode": "positive", "ppm": 5, "instrument_type": "Orbitrap", "diagnosis": True})
        print(f"job {job['id']}: {n_files} files")
        t1 = time.time()
        while job["status"] not in ("COMPLETED", "ERROR", "CANCELLED"):
            if time.time() - t1 > TIMEOUT_JOB:
                fail("job timed out")
            time.sleep(2)
            job = c.json(f"/api/jobs/{job['id']}")
        log = c.req(f"/api/jobs/{job['id']}/log")[1].decode(errors="replace")
        print(f"job {job['status']} in {time.time() - t1:.0f} s: {job['message']}")
        if job["status"] != "COMPLETED":
            print(log[-3000:])
            fail("job did not complete")

        preview = c.json(f"/api/jobs/{job['id']}/preview")
        dropped = [l for l in log.splitlines() if "Failed to extract" in l]
        print(f"preview: {preview['n_features']} features, {len(preview['samples'])} samples")
        if dropped or len(preview["samples"]) != n_files:
            print("\n".join(dropped[:20]))
            fail(f"{n_files - len(preview['samples'])} of {n_files} files were dropped")
        if not preview["rt_align"]:
            fail("no RT alignment data in the preview")

        c.json(f"/api/jobs/{job['id']}?delete_results=true", method="DELETE")
    finally:
        try:
            c.req("/api/quit", "POST")
        except OSError:
            pass

    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        fail("app did not exit after /api/quit")
    if lock.exists():
        fail("lock file left behind")
    shutil.rmtree(data_dir, ignore_errors=True)
    print("PASS")


if __name__ == "__main__":
    main()

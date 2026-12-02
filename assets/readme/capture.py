"""Regenerate the README screenshots from the demo (synthetic data, nothing connects anywhere).

  .venv/Scripts/python assets/readme/capture.py [review-light results-dark ...]

Each shot serves `gui.py --demo --demo-screen=<screen> --theme=<theme>`, opens it in headless Edge or
Chrome at 1280x800 (1.25x, 1600x1000 px) through the DevTools protocol, and saves assets/readme/<shot>.png.
Set BROWSER to the browser executable if it isn't found."""
import asyncio
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets  # comes with flet-web

ROOT = Path(__file__).resolve().parents[2]
SHOTS = sys.argv[1:] or ["review-light", "review-dark", "results-light", "results-dark", "connect-dark"]
BROWSER = os.environ.get("BROWSER") or next(p for p in (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    shutil.which("google-chrome"), shutil.which("chromium"), shutil.which("microsoft-edge"), "") if p and os.path.exists(p))


def get(url, as_json=True):
    for _ in range(100):
        try:
            with urllib.request.urlopen(url) as r:
                return json.load(r) if as_json else r.status
        except OSError:
            time.sleep(0.3)
    raise RuntimeError(f"no answer from {url}")


async def capture(out: Path, port: int):
    page = next(t for t in get(f"http://127.0.0.1:{port}/json") if t["type"] == "page")
    async with websockets.connect(page["webSocketDebuggerUrl"], max_size=2 ** 27) as ws:
        async def call(i, method, **params):
            await ws.send(json.dumps({"id": i, "method": method, "params": params}))
            while (msg := json.loads(await ws.recv())).get("id") != i:
                pass
            return msg["result"]
        await call(1, "Emulation.setDeviceMetricsOverride", width=1280, height=800, deviceScaleFactor=1.25, mobile=False)
        await call(2, "Page.navigate", url="http://127.0.0.1:8559")
        await asyncio.sleep(12)  # the autoplay walks to the screen; fonts settle
        out.write_bytes(base64.b64decode((await call(3, "Page.captureScreenshot", format="png"))["data"]))


for n, shot in enumerate(SHOTS):
    port = 9334 + n  # a fresh browser each time
    screen, theme = shot.split("-")
    env = dict(os.environ, BINDAY_PORT="8559")
    app = subprocess.Popen([sys.executable, "gui.py", "--demo", f"--demo-screen={screen}", f"--theme={theme}"], cwd=ROOT, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    profile = tempfile.mkdtemp()
    browser = subprocess.Popen([BROWSER, "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
                                "--no-first-run", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        get("http://127.0.0.1:8559/", as_json=False)
        asyncio.run(capture(Path(__file__).parent / f"{shot}.png", port))
        print(shot, flush=True)
    finally:
        if os.name == "nt":  # the browser forks helpers: end the whole tree this script started
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(browser.pid)], capture_output=True)
        browser.kill()
        app.kill()
        shutil.rmtree(profile, ignore_errors=True)

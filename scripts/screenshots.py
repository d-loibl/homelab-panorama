#!/usr/bin/env python3
"""Regenerate the README screenshots from demo mode.

    uv run --with playwright scripts/screenshots.py
    # first run only: uv run --with playwright playwright install chromium

Starts Panorama with PANORAMA_MODE=demo on a free port, drives headless Chromium and
writes PNGs to docs/img/. Demo data only - never point this at a live instance.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "img"

CHROMIUM_ARGS = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_healthy(url: str, timeout: float = 30) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/healthz", timeout=2) as r:
                if r.status == 200:
                    return
        except OSError:
            pass
        time.sleep(0.3)
    raise RuntimeError("Panorama did not come up")


def wait_scene(page: Page, settle: float) -> None:
    page.wait_for_function(
        "() => window.orbit && window.orbit.graph && window.orbit.graph.state"
        " && window.orbit.graph.state.nodes.length > 0",
        timeout=30_000,
    )
    page.wait_for_timeout(int(settle * 1000))  # intro animation + layout settle


def click_node(page: Page, label: str) -> None:
    pos = page.evaluate(
        """(label) => {
            const o = window.orbit;
            const n = o.graph.state.nodes.find((x) => x.label === label);
            if (!n) return null;
            const p = o.layout.get(n.id);
            const v = new o.camera.position.constructor(p.x, p.y, p.z).project(o.camera);
            return [(v.x * 0.5 + 0.5) * innerWidth, (-v.y * 0.5 + 0.5) * innerHeight];
        }""",
        label,
    )
    if not pos:
        raise RuntimeError(f"node {label!r} not found")
    page.mouse.click(*pos)
    page.wait_for_timeout(1200)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    env = {**os.environ, "PANORAMA_MODE": "demo", "ROUTER_ENABLED": "true",
           "PANORAMA_LANGUAGE": "en"}
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port), "--no-access-log"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
    )
    try:
        wait_healthy(url)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(args=CHROMIUM_ARGS)

            # 1) Hero: full scene, desktop
            page = browser.new_page(viewport={"width": 1600, "height": 900}, device_scale_factor=1)
            page.goto(url)
            wait_scene(page, settle=9)
            page.keyboard.press("Space")  # stop auto-rotation for a sharp frame
            page.wait_for_timeout(600)
            page.screenshot(path=OUT / "hero.png")

            # 2) Detail panel for a busy service
            click_node(page, "immich")
            page.screenshot(path=OUT / "detail.png")
            page.close()

            # 3) Wide 1920 shot with labels
            page = browser.new_page(viewport={"width": 1920, "height": 1080})
            page.goto(url)
            wait_scene(page, settle=9)
            page.keyboard.press("Space")
            page.wait_for_timeout(600)
            page.screenshot(path=OUT / "wide.png")
            page.close()

            # 4) Phone
            page = browser.new_page(
                viewport={"width": 390, "height": 844}, device_scale_factor=2,
                is_mobile=True, has_touch=True,
            )
            page.goto(url)
            wait_scene(page, settle=9)
            page.screenshot(path=OUT / "phone.png")
            page.close()
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=10)

    for p in sorted(OUT.glob("*.png")):
        print(f"{p.relative_to(ROOT)}  {p.stat().st_size // 1024} KiB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

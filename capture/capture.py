#!/usr/bin/env python3
"""Screenshots of both workflow canvases and one short recording per version, from the running demo stack.

The recordings show the same accident on both versions: the sheet refuses one save. A file is only
kept if the stack really ended up in the state the recording is meant to show.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

N8N, FAKE, OUT = "http://localhost:5678", "http://fake-google:8080", Path("/out")
# A throwaway owner for a container that is deleted afterwards.
OWNER = {"email": "owner@example.com", "firstName": "Demo", "lastName": "Owner", "password": "Throwaway-pass-1"}
VERSIONS = {"before": ("demoEnquiriesBefore", 8), "after": ("demoEnquiriesAfter", 19)}
VISITOR = {"name": "Priya Nair", "email": "priya.nair@example.com", "phone": "555-0103",
           "message": "Art studio with a skylight, budget $24,000, ready to start in March."}
SIZE = {"width": 1600, "height": 900}


def call(url: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        text = r.read()
    return json.loads(text) if text else {}


def open_canvas(page: Page, workflow: str, nodes: int) -> None:
    page.goto(f"{N8N}/workflow/{workflow}", wait_until="load")
    page.wait_for_selector(".vue-flow__node", timeout=60_000)
    page.wait_for_timeout(2000)
    for name in ("Got it", "Close", "Skip", "Dismiss"):
        for button in page.get_by_role("button", name=name, exact=True).all():
            try:
                button.click(timeout=500)
            except Exception:  # a popup that is already gone is fine
                pass
    page.keyboard.press("Shift+1")  # zoom to fit
    page.wait_for_timeout(1500)
    found = page.locator(".vue-flow__node").count()
    if found < nodes:
        raise RuntimeError(f"{workflow}: {found} nodes on the canvas, expected at least {nodes}")


def record(browser, storage, version: str) -> None:
    workflow, nodes = VERSIONS[version]
    call(f"{FAKE}/reset", {})
    call(f"{FAKE}/faults", {"op": "sheets.write", "mode": "reject", "match": VISITOR["name"]})
    tmp = Path("/tmp/video") / version
    ctx = browser.new_context(viewport=SIZE, storage_state=storage, record_video_dir=str(tmp), record_video_size=SIZE)
    page = ctx.new_page()
    open_canvas(page, workflow, nodes)
    page.wait_for_timeout(3000)
    page.goto(f"{FAKE}/?only={version}")
    page.wait_for_timeout(3000)
    call(f"{N8N}/webhook/demo-enquiry-{version}", VISITOR)
    page.goto(f"{N8N}/workflow/{workflow}/executions")
    saved = False
    deadline = time.time() + (15 if version == "before" else 90)
    while time.time() < deadline and not saved:
        page.wait_for_timeout(1000)
        rows = call(f"{FAKE}/state")["sheets"][f"demo-sheet-{version}"]["rows"]
        saved = bool(rows) and rows[0].get("Status", "") in ("", "Sales emailed")
    page.wait_for_timeout(10_000)  # the repaired version pauses 8 s before it finishes
    page.reload()
    page.wait_for_timeout(5000)
    page.goto(f"{FAKE}/?only={version}")
    page.wait_for_timeout(5000)
    fired = call(f"{FAKE}/state")["faults"][0]["fired"]
    video = page.video.path()
    ctx.close()
    if fired != 1 or saved != (version == "after"):
        raise RuntimeError(f"{version}: fault fired {fired}x, enquiry saved: {saved}. Recording not kept.")
    shutil.copy(video, OUT / f"recording-{version}.webm")
    print(f"wrote recording-{version}.webm")


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport=SIZE, device_scale_factor=2)
        ctx.request.post(f"{N8N}/rest/owner/setup", data=OWNER)  # refused once an owner exists; then just log in
        login = ctx.request.post(f"{N8N}/rest/login", data={"emailOrLdapLoginId": OWNER["email"], "password": OWNER["password"]})
        if not login.ok:
            print(f"login failed: {login.status} {login.text()[:200]}")
            return 1
        page = ctx.new_page()
        for version, (workflow, nodes) in VERSIONS.items():
            open_canvas(page, workflow, nodes)
            page.screenshot(path=str(OUT / f"canvas-{version}.png"))
            print(f"wrote canvas-{version}.png")
        storage = ctx.storage_state()
        ctx.close()
        for version in VERSIONS:
            record(browser, storage, version)
        browser.close()
    owner = OUT.stat()
    for f in [*OUT.glob("*.png"), *OUT.glob("*.webm")]:
        os.chown(f, owner.st_uid, owner.st_gid)
    return 0


if __name__ == "__main__":
    sys.exit(main())

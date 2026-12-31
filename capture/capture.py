#!/usr/bin/env python3
"""Screenshots of both workflow canvases and one short film per version, from the running demo stack.

The films show the same accident on both versions: the sheet refuses one save. A film is a series of real
browser screenshots. Page loads are left out, captions and coloured frames are added (film.py). Every caption
is shown only after the stack has confirmed what it says; otherwise the run fails and nothing is kept.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import Locator, Page, sync_playwright

from film import AMBER, GREEN, RED, Mark, Scene, Shot, write_gif, write_webm

N8N, FAKE, OUT = "http://localhost:5678", "http://fake-google:8080", Path("/out")
# A throwaway owner for a container that is deleted afterwards.
OWNER = {"email": "owner@example.com", "firstName": "Demo", "lastName": "Owner", "password": "Throwaway-pass-1"}
VERSIONS = {"before": ("demoEnquiriesBefore", 8), "after": ("demoEnquiriesAfter", 19)}
VISITOR = {"name": "Priya Nair", "email": "priya.nair@example.com", "phone": "555-0103",
           "message": "Art studio with a skylight, budget $24,000, ready to start in March."}
PICTURE, FILM = {"width": 1600, "height": 900}, {"width": 1280, "height": 720}
# n8n opens its "Production Checklist" over the canvas the first time a browser sees a published workflow.
CHECKLIST = ('[data-test-id="suggested-actions-close"], [data-test-id="suggested-action-item"], '
             '[data-test-id="suggested-action-ignore-all"]')
MUST_BE_VISIBLE = ("Read me", "Website form", "Start test")
WAIT_SPEED = 10


def call(url: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        text = r.read()
    return json.loads(text) if text else {}


def wait_for(what: str, check: Callable[[], object], seconds: float):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if found := check():
            return found
        time.sleep(0.25)
    raise RuntimeError(f"not seen within {seconds:.0f} s: {what}")


def node(page: Page, name: str) -> Locator:
    return page.locator(f'.vue-flow__node:has([data-node-name="{name}"])').first


def in_the_way(page: Page, canvas: bool) -> list[str]:
    """What spoils the picture: the checklist anywhere, or anything lying over the entry nodes and the note."""
    found = []
    if page.locator(CHECKLIST).filter(visible=True).count() or \
            page.get_by_text(re.compile("production checklist", re.I)).filter(visible=True).count():
        found.append("the Production Checklist is on the picture")
    for name in MUST_BE_VISIBLE if canvas else ():
        if not node(page, name).count():
            found.append(f'"{name}" is missing')
            continue
        # Nine points per node: the topmost element there has to belong to the canvas, not to something above it.
        covered = node(page, name).evaluate("""n => { const b = n.getBoundingClientRect(), at = [0.1, 0.5, 0.9];
            return at.some(x => at.some(y => !document.elementFromPoint(b.x + b.width * x, b.y + b.height * y)?.closest('.vue-flow'))) }""")
        if covered:
            found.append(f'"{name}" is covered or outside the picture')
    return found


def photo(page: Page, canvas: bool = False) -> bytes:
    """A screenshot that was clean just before and just after it was taken. Closes the checklist; fails if it stays."""
    problems = []
    for _ in range(6):
        close = page.get_by_test_id("suggested-actions-close").filter(visible=True)
        if close.count():
            print("  the Production Checklist was open; closing it")
            try:
                close.first.click(timeout=2000)
            except Exception:  # it may close by itself; the check below decides
                pass
            page.mouse.move(page.viewport_size["width"] - 3, page.viewport_size["height"] - 3)
            page.wait_for_timeout(700)
        problems = in_the_way(page, canvas)
        if not problems:
            png = page.screenshot()
            problems = in_the_way(page, canvas)
            if not problems:
                return png
        page.wait_for_timeout(500)
    raise RuntimeError("; ".join(problems) + ". Nothing kept.")


def open_canvas(page: Page, workflow: str, nodes: int) -> None:
    page.goto(f"{N8N}/workflow/{workflow}", wait_until="load")
    page.wait_for_selector(".vue-flow__node", timeout=60_000)
    page.wait_for_timeout(3000)  # the checklist opens a moment after the canvas
    for name in ("Got it", "Close", "Skip", "Dismiss"):
        for button in page.get_by_role("button", name=name, exact=True).all():
            try:
                button.click(timeout=500)
            except Exception:  # a popup that is already gone is fine
                pass
    photo(page)  # closes the checklist, so that the key below reaches the canvas
    page.keyboard.press("Shift+1")  # zoom to fit
    page.wait_for_timeout(1500)
    found = page.locator(".vue-flow__node").count()
    if found < nodes:
        raise RuntimeError(f"{workflow}: {found} nodes on the canvas, expected at least {nodes}")


def record(browser, storage, version: str, out: Path) -> None:
    workflow, nodes = VERSIONS[version]
    call(f"{FAKE}/reset", {})
    call(f"{FAKE}/faults", {"op": "sheets.write", "mode": "reject", "match": VISITOR["name"]})
    ctx = browser.new_context(viewport=FILM, storage_state=storage)
    page = ctx.new_page()
    scenes: list[Scene] = []
    sent = time.monotonic()

    def executions() -> dict[str, str]:
        r = ctx.request.get(f"{N8N}/rest/executions", params={"filter": json.dumps({"workflowId": workflow}), "limit": "20"})
        if not r.ok:
            raise RuntimeError(f"list of executions: HTTP {r.status}")
        return {str(x["id"]): x["status"] for x in r.json()["data"]["results"]}

    def stored() -> tuple[int, list[dict], list[dict]]:
        s = call(f"{FAKE}/state")
        return s["faults"][0]["fired"], s["sheets"][f"demo-sheet-{version}"]["rows"], s["drafts"]

    def scene(caption: str, seconds: float, gif: float | None, *, canvas: bool = False, speed: int = 1,
              marks: Callable[[], list[Mark]] = list, until: Callable[[], bool] | None = None) -> None:
        """Films for `seconds`, or until something has happened, which must be within `seconds`."""
        shots, begin = [], time.monotonic()
        started = begin
        while True:
            shot = Shot(photo(page, canvas), 0, marks(), round(started - sent))
            page.wait_for_timeout(200 if speed == 1 else 500)
            done, now = until is not None and until(), time.monotonic()
            shot.seconds, started = now - started, now
            shots.append(shot)
            if done or (until is None and now - begin >= seconds):
                break
            if now - begin > seconds:
                raise RuntimeError(f'{version}: "{caption}" lasted longer than {seconds:.0f} s')
        scenes.append(Scene(caption, shots, speed, gif))

    def mark(name: str, colour: str) -> list[Mark]:
        return [Mark(node(page, name).bounding_box(), colour, name)]

    earlier = executions()
    open_canvas(page, workflow, nodes)
    scene("Before the repair: a $24,000 enquiry is about to arrive" if version == "before" else
          "After the repair: the same enquiry, the same accident", 4, 3, canvas=True)

    sent = time.monotonic()
    call(f"{N8N}/webhook/demo-enquiry-{version}", VISITOR)
    wait_for("the refused save", lambda: stored()[0] == 1, 60)
    if stored()[1]:
        raise RuntimeError(f"{version}: the enquiry was stored although the save was refused")
    scene("The spreadsheet refuses this save", 4, 3.5, canvas=True, marks=lambda: mark("Save to spreadsheet", RED))

    def finished() -> str | None:
        return next((i for i, status in executions().items() if i not in earlier and status not in ("new", "running", "waiting")), None)

    if version == "after":
        def where() -> list[Mark]:
            return mark("Save to spreadsheet", GREEN) if stored()[1] else mark("Wait 25 seconds, try again", AMBER)
        scene("It waits 25 seconds, then tries again", 100, None, canvas=True, speed=WAIT_SPEED, marks=where,
              until=lambda: finished() is not None)
    run = wait_for("the end of the run", finished, 60)
    status, (fired, rows, drafts) = executions()[run], stored()
    seen = (status, fired, [r.get("Status") for r in rows], len(drafts))
    expected = ("success", 1, [], 0) if version == "before" else ("success", 1, ["Sales emailed"], 1)
    if seen != expected:
        raise RuntimeError(f"{version}: run, faults, rows, drafts are {seen}, expected {expected}")

    page.goto(f"{N8N}/workflow/{workflow}/executions/{run}", wait_until="load")
    label = page.get_by_test_id("execution-preview-label")
    label.wait_for(timeout=60_000)
    page.locator('[data-test-id="execution-preview-host"] .vue-flow__node').nth(nodes - 1).wait_for(timeout=60_000)
    page.wait_for_timeout(2000)
    scene("Run is green, but the enquiry is gone" if version == "before" else "Second try worked: the run is green",
          4, 3.5 if version == "before" else 3, marks=lambda: [Mark(label.bounding_box(), GREEN)])

    page.goto(f"{FAKE}/?only={version}")
    page.evaluate("document.body.style.zoom = 1.35")
    scene("Run is green, but the enquiry is gone" if version == "before" else "The enquiry is saved, and sales has its email draft", 6, 5)
    ctx.close()

    webm, gif = out / f"recording-{version}.webm", out / f"recording-{version}.gif"
    print(f"{webm.name}: {write_webm(scenes, webm):.1f} s, {webm.stat().st_size:,} bytes")
    print(f"{gif.name}: {write_gif(scenes, gif):.1f} s, {gif.stat().st_size:,} bytes")


def main() -> int:
    for old in [*OUT.glob("canvas-*.png"), *OUT.glob("recording-*")]:
        old.unlink()  # a failed run must not leave pictures of an earlier one behind
    tmp = Path(tempfile.mkdtemp())
    with sync_playwright() as p:
        p.selectors.set_test_id_attribute("data-test-id")  # n8n's spelling; Playwright expects data-testid
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport=PICTURE, device_scale_factor=2)
        ctx.request.post(f"{N8N}/rest/owner/setup", data=OWNER)  # refused once an owner exists; then just log in
        login = ctx.request.post(f"{N8N}/rest/login", data={"emailOrLdapLoginId": OWNER["email"], "password": OWNER["password"]})
        if not login.ok:
            print(f"login failed: {login.status} {login.text()[:200]}")
            return 1
        page = ctx.new_page()
        for version, (workflow, nodes) in VERSIONS.items():
            open_canvas(page, workflow, nodes)
            (tmp / f"canvas-{version}.png").write_bytes(photo(page, canvas=True))
            print(f"canvas-{version}.png: no checklist, entry nodes and note uncovered")
        storage = ctx.storage_state()
        ctx.close()
        for version in VERSIONS:
            record(browser, storage, version, tmp)
        browser.close()
    owner = OUT.stat()
    for f in sorted(tmp.iterdir()):
        shutil.copyfile(f, OUT / f.name)
        os.chown(OUT / f.name, owner.st_uid, owner.st_gid)
        print(f"wrote {f.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Fills the two generated parts of README.md from files that exist: the acceptance result and the media.

    python3 scripts/update_readme.py           rewrite README.md
    python3 scripts/update_readme.py --check   fail if README.md claims anything else
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
REPORT = "reports/acceptance.md"
MEDIA = {
    "docs/media/recording-before.gif": "![Before the repair: the spreadsheet refuses one save, the run is green, the enquiry is gone]({})",
    "docs/media/recording-before.webm": "[Full recording, before the repair (WebM)]({})",
    "docs/media/recording-after.gif": "![After the repair: the same accident, the second try works and the enquiry is saved]({})",
    "docs/media/recording-after.webm": "[Full recording, after the repair (WebM)]({})",
    "docs/media/canvas-before.png": "![Workflow before the repair]({})",
    "docs/media/canvas-after.png": "![Workflow after the repair]({})",
}


def acceptance() -> str:
    data = ROOT / "reports/acceptance.json"
    label = "Automated suite, real n8n against the fake Google"
    if not data.exists():
        return f"| {label} | **Not run yet.** [{REPORT}]({REPORT}) is a placeholder until the first run |"
    run = json.loads(data.read_text())
    if not run["finished"] or run["aborted"] or not run["results"]:
        return f"| {label} | **Last run did not finish**, see [{REPORT}]({REPORT}) |"

    def passed(version: str) -> str:
        rows = [r for r in run["results"] if r["version"] == version]
        return f"[{sum(r['pass'] for r in rows)} of {len(rows)}]({REPORT})"
    return (f"| {label} | Version before the repair behaves as described, faults included: {passed('before')} tests. "
            f"Version after: {passed('after')} tests. n8n {run['n8n']}, {run['startedAt'][:10]} |")


def media() -> str:
    there = [text.format(path) for path, text in MEDIA.items() if (ROOT / path).exists()]
    if not there:
        return ("*No pictures yet.* The GitHub Actions run produces them; "
                "where they will go and how: [docs/media/README.md](docs/media/README.md).")
    return "\n\n".join(there)


def fill(text: str, name: str, content: str) -> str:
    pattern = rf"(<!-- {name}:start -->\n).*?(\n<!-- {name}:end -->)"
    if not re.search(pattern, text, re.S):
        raise SystemExit(f"README.md has no {name} markers")
    return re.sub(pattern, lambda m: m[1] + content + m[2], text, flags=re.S)


def main() -> int:
    old = README.read_text()
    # The table row cannot sit between comment lines without breaking the table, so it is found by its first cell.
    new, n = re.subn(r"^\| Automated suite, .*$", lambda _: acceptance(), old, flags=re.M)
    if n != 1:
        raise SystemExit("README.md: the row of the automated suite is missing")
    new = fill(new, "media", media())
    if "--check" in sys.argv:
        if new != old:
            print("README.md does not match the reports; run python3 scripts/update_readme.py")
            return 1
        print("README.md matches the reports")
        return 0
    README.write_text(new)
    return 0


if __name__ == "__main__":
    sys.exit(main())

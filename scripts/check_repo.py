#!/usr/bin/env python3
"""Repository hygiene: no secrets, no real addresses, pinned versions, working links, importable workflows."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEXT = {".md", ".py", ".mjs", ".json", ".yml", ".yaml", "", ".txt"}
FORBIDDEN = {
    "email address outside example.com": r"[\w.+-]+@(?!example\.com\b)[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b",
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY",
    "API key or token": r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_\w{20,}|github_pat_\w+|xox[abprs]-[\w-]+|AIza[\w-]{30,}|ya29\.[\w-]+|GOCSPX-[\w-]+|AKIA[0-9A-Z]{16})",
    "UUID (task or run id)": r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    "private network address": r"\b(?:10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+)\b",
    "home directory": r"/home/(?!node\b)\w+",
}
problems: list[str] = []


def files() -> list[Path]:
    listed = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True)
    if listed.returncode == 0 and listed.stdout:
        return [ROOT / f for f in listed.stdout.splitlines() if (ROOT / f).is_file()]
    return [f for f in ROOT.rglob("*") if f.is_file() and not {".git", "__pycache__"} & set(f.parts)]


def main() -> int:
    for f in files():
        if f.suffix not in TEXT:
            continue
        name, text = f.relative_to(ROOT), f.read_text()
        for label, pattern in FORBIDDEN.items():
            for m in re.finditer(pattern, text):
                problems.append(f"{name}: {label}: {m[0]}")
        for image in re.findall(r"^\s*(?:image:|FROM|x-n8n-image: &n8n-image)\s+([^*\s]+)$", text, re.M) if "compose" in f.name or f.name == "Dockerfile" else []:
            if not re.search(r":[\w.-]+@sha256:[0-9a-f]{64}$", image):
                problems.append(f"{name}: image without version and digest: {image}")
        if f.suffix == ".md":
            for target in re.findall(r"\]\(([^)#\s]+)[^)]*\)", text):
                if not target.startswith("http") and not (f.parent / target).exists():
                    problems.append(f"{name}: broken link: {target}")

    n8n = {re.search(r"n8nio/n8n:\S+", (ROOT / c).read_text())[0] for c in ("docker-compose.yml", "compose.demo.yml")}
    if len(n8n) != 1:
        problems.append(f"the two compose files use different n8n images: {n8n}")

    for v in ("before", "after"):
        text = (ROOT / f"workflows/demo-enquiries-{v}.json").read_text()
        w = json.loads(text)
        names = {n["name"] for n in w["nodes"]}
        for source, out in w["connections"].items():
            for t in (t for branch in out["main"] for t in branch or []):
                if source not in names or t["node"] not in names:
                    problems.append(f"{v}: connection to a missing node: {source} -> {t['node']}")
        for placeholder in ("YOUR_SPREADSHEET_ID", "YOUR_SHEET_TAB_NAME", "YOUR_GOOGLE_SHEETS_CREDENTIAL_ID", "YOUR_GMAIL_CREDENTIAL_ID"):
            if placeholder not in text:
                problems.append(f"{v}: placeholder {placeholder} was replaced")
        for n in w["nodes"]:
            if n["type"].endswith(".gmail") and (n["parameters"]["resource"], n["parameters"]["operation"]) != ("draft", "create"):
                problems.append(f"{v}: {n['name']} does more than create a draft")

    print("\n".join(problems) or "repository checks passed")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

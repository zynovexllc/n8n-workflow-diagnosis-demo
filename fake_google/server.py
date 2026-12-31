#!/usr/bin/env python3
"""A small stand-in for the parts of Google Sheets, Gmail and Google OAuth that the two workflows call.

n8n's own Google Sheets and Gmail nodes talk to it unchanged: inside the Docker network the Google
host names resolve to this container, and n8n trusts the certificate authority created at start-up.

    :443   the Google endpoints, over TLS
    :8080  control API and a page that shows the sheets and drafts (never used by the workflows)

Standard library only. What it does and does not imitate: docs/fake-google.md
"""

from __future__ import annotations

import base64
import email
import email.policy
import html
import itertools
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

HOSTS = ["sheets.googleapis.com", "gmail.googleapis.com", "www.googleapis.com", "oauth2.googleapis.com"]
# Accepted by this fake only. Not a credential for anything.
ACCESS_TOKEN = "fake-access-token"
TAB = "Enquiries"
HEADERS = {
    "demo-sheet-before": ["Received", "Name", "Email", "Phone", "Message"],
    "demo-sheet-after": ["Enquiry ID", "Received", "Name", "Email", "Phone", "Message", "Status"],
}
OPS = {"sheets.read", "sheets.grid", "sheets.write", "sheets.update", "gmail.draft"}
MODES = {"reject", "lost_reply"}


class GoogleError(Exception):
    def __init__(self, code: int, status: str, message: str):
        super().__init__(message)
        self.code, self.status, self.message = code, status, message


def column_index(letters: str) -> int:
    n = 0
    for c in letters:
        n = n * 26 + ord(c) - 64
    return n - 1


def parse_range(text: str) -> tuple[str, str | None, int | None, str | None, int | None]:
    """'Tab' | Tab!5:5 | Tab!G5 | Tab!A:Z -> (tab, first column, first row, last column, last row)."""
    m = re.fullmatch(r"(?:'((?:[^']|'')+)'|([^!']+))(?:!(.+))?", text)
    if not m:
        raise GoogleError(400, "INVALID_ARGUMENT", f"Unable to parse range: {text}")
    tab = (m[1] or m[2]).replace("''", "'")
    if not m[3]:
        return tab, None, None, None, None
    a = re.fullmatch(r"([A-Z]*)(\d*)(?::([A-Z]*)(\d*))?", m[3])
    if not a:
        raise GoogleError(400, "INVALID_ARGUMENT", f"Unable to parse range: {text}")
    single = ":" not in m[3]
    c1, r1 = a[1] or None, int(a[2]) if a[2] else None
    c2, r2 = (c1, r1) if single else (a[3] or None, int(a[4]) if a[4] else None)
    return tab, c1, r1, c2, r2


class Sheet:
    def __init__(self, headers: list[str]):
        self.rows: list[list] = [list(headers)]
        self.row_count, self.column_count = 1000, 26

    def set(self, row: int, col: int, values: list) -> None:
        if row > self.row_count:
            raise GoogleError(400, "INVALID_ARGUMENT",
                              f"Range ({TAB}!{row}:{row}) exceeds grid limits. Max rows: {self.row_count}")
        while len(self.rows) < row:
            self.rows.append([])
        line = self.rows[row - 1]
        while len(line) < col + len(values):
            line.append("")
        for i, v in enumerate(values):
            if v is not None:
                line[col + i] = v

    def visible(self) -> list[list]:
        """Like the Sheets API: trailing empty cells and trailing empty rows are left out."""
        out = []
        for row in self.rows:
            row = list(row)
            while row and row[-1] == "":
                row.pop()
            out.append(row)
        while out and not out[-1]:
            out.pop()
        return out

    def records(self) -> list[dict]:
        rows = self.visible()
        if not rows:
            return []
        return [{h: (r[i] if i < len(r) else "") for i, h in enumerate(rows[0])} for r in rows[1:]]


class World:
    def __init__(self):
        self.lock = threading.RLock()
        self.reset()

    def reset(self) -> None:
        self.sheets = {k: Sheet(v) for k, v in HEADERS.items()}
        self.drafts: list[dict] = []
        self.faults: list[dict] = []
        self.requests: list[dict] = []
        self.errors: list[dict] = []
        self.ids = itertools.count(1)

    def fault_for(self, op: str, sheet: str | None, text: str) -> dict | None:
        for f in self.faults:
            if f["op"] != op or (f["sheet"] and f["sheet"] != sheet) or f["match"].lower() not in text.lower():
                continue
            f["seen"] += 1
            if f["seen"] > f["skip"] and f["fired"] < f["times"]:
                f["fired"] += 1
                return f
        return None

    def state(self) -> dict:
        return {
            "sheets": {k: {"headers": (s.visible() or [[]])[0], "rows": s.records()} for k, s in self.sheets.items()},
            "drafts": self.drafts,
            "faults": self.faults,
            "requests": self.requests,
            "errors": self.errors,
        }


WORLD = World()


def text_of(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def decode_draft(raw: str) -> dict:
    data = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    msg = email.message_from_bytes(data, policy=email.policy.default)
    part = msg.get_body(preferencelist=("plain", "html"))
    body = part.get_content().replace("\r\n", "\n").strip() if part else ""
    if part and part.get_param("format") == "flowed":
        body = body.replace(" \n", " ")
    return {"to": str(msg["To"] or ""), "cc": str(msg["Cc"] or ""), "bcc": str(msg["Bcc"] or ""), "subject": str(msg["Subject"] or ""), "body": body}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 120

    def log_message(self, fmt, *args):
        pass

    def body(self) -> bytes:
        if "chunked" not in (self.headers.get("Transfer-Encoding") or "").lower():
            return self.rfile.read(int(self.headers.get("Content-Length") or 0))
        data = b""
        while size := int(self.rfile.readline().split(b";")[0], 16):
            data += self.rfile.read(size)
            self.rfile.readline()
        while self.rfile.readline().strip():
            pass
        return data

    def send(self, code: int, payload, content_type: str = "application/json; charset=UTF-8") -> None:
        data = payload.encode() if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")

    def do_PUT(self):
        self.handle_request("PUT")


class Google(Handler):
    def handle_request(self, method: str) -> None:
        raw = self.body()
        url = urlsplit(self.path)
        path = unquote(url.path)
        entry = {"at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                 "host": (self.headers.get("Host") or "").split(":")[0], "method": method, "path": path}
        try:
            if path == "/token" and method == "POST":
                self.send(200, {"access_token": ACCESS_TOKEN, "expires_in": 3599, "token_type": "Bearer"})
                return
            if self.headers.get("Authorization") != f"Bearer {ACCESS_TOKEN}":
                raise GoogleError(401, "UNAUTHENTICATED", "Request had invalid authentication credentials.")
            data = json.loads(raw) if raw else {}
            with WORLD.lock:
                op, sheet_id, text, action = self.route(method, path, parse_qs(url.query), data)
                fault = WORLD.fault_for(op, sheet_id, text)
                entry.update(op=op, sheet=sheet_id, fault=fault["mode"] if fault else None)
                WORLD.requests.append(entry)
                if fault and fault["mode"] == "reject":
                    raise GoogleError(fault["status"], "UNAVAILABLE", "The service is currently unavailable.")
                result = action()
            if fault:  # lost_reply: the change is stored, the caller never hears about it
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)
                return
            self.send(200, result)
        except (GoogleError, KeyError, ValueError, TypeError, AttributeError) as e:
            if not isinstance(e, GoogleError):
                e = GoogleError(400, "INVALID_ARGUMENT", f"Request not understood by this fake: {type(e).__name__}: {e}")
            if not entry.get("fault"):
                # Nobody asked for this error: the acceptance suite fails any test that has one.
                with WORLD.lock:
                    WORLD.errors.append({**entry, "code": e.code, "error": e.message})
            self.send(e.code, {"error": {"code": e.code, "message": e.message, "status": e.status}})

    def route(self, method: str, path: str, query: dict, data: dict):
        if method == "POST" and path == "/gmail/v1/users/me/drafts":
            draft = decode_draft(data["message"]["raw"])

            def create():
                n = next(WORLD.ids)
                WORLD.drafts.append({"id": f"r-{n}", **draft})
                return {"id": f"r-{n}", "message": {"id": f"m-{n}", "threadId": f"m-{n}", "labelIds": ["DRAFT"]}}
            return "gmail.draft", None, "\n".join(draft.values()), create

        m = re.fullmatch(r"/v4/spreadsheets/([^/:]+)(.*)", path)
        if not m:
            raise GoogleError(404, "NOT_FOUND", f"Not implemented in this fake: {method} {path}")
        sheet_id, rest = m[1], m[2]
        sheet = WORLD.sheets.get(sheet_id)
        if not sheet:
            raise GoogleError(404, "NOT_FOUND", "Requested entity was not found.")

        if method == "GET" and rest == "":
            return "sheets.read", sheet_id, "", lambda: {"sheets": [{"properties": {
                "sheetId": 0, "title": TAB, "index": 0, "sheetType": "GRID",
                "gridProperties": {"rowCount": sheet.row_count, "columnCount": sheet.column_count}}}]}

        if method == "POST" and rest == ":batchUpdate":
            def grow():
                for r in data["requests"]:
                    d = r.get("appendDimension")
                    if not d:
                        raise GoogleError(400, "INVALID_ARGUMENT", "Only appendDimension is implemented in this fake.")
                    if d["dimension"] == "ROWS":
                        sheet.row_count += d["length"]
                    else:
                        sheet.column_count += d["length"]
                return {"spreadsheetId": sheet_id, "replies": [{} for _ in data["requests"]]}
            return "sheets.grid", sheet_id, text_of(data), grow

        if method == "POST" and rest == "/values:batchUpdate":
            def update():
                for d in data["data"]:
                    self.write(sheet, d["range"], d["values"])
                return {"spreadsheetId": sheet_id, "totalUpdatedCells": sum(len(v) for d in data["data"] for v in d["values"])}
            return "sheets.update", sheet_id, text_of(data), update

        m = re.fullmatch(r"/values/(.+)", rest)
        if m and method == "GET":
            return "sheets.read", sheet_id, "", lambda: self.read(sheet, m[1])
        if m and method == "PUT":
            def put():
                self.write(sheet, m[1], data["values"])
                return {"spreadsheetId": sheet_id, "updatedRange": m[1], "updatedRows": len(data["values"])}
            return "sheets.write", sheet_id, text_of(data), put
        raise GoogleError(404, "NOT_FOUND", f"Not implemented in this fake: {method} {path}")

    @staticmethod
    def check_tab(tab: str) -> None:
        if tab != TAB:
            raise GoogleError(400, "INVALID_ARGUMENT", f"Unable to parse range: {tab}")

    def write(self, sheet: Sheet, where: str, values: list[list]) -> None:
        tab, c1, r1, _, _ = parse_range(where)
        self.check_tab(tab)
        for i, line in enumerate(values):
            sheet.set((r1 or 1) + i, column_index(c1) if c1 else 0, line)

    def read(self, sheet: Sheet, where: str) -> dict:
        tab, c1, r1, c2, r2 = parse_range(where)
        self.check_tab(tab)
        first, last = column_index(c1) if c1 else 0, column_index(c2) + 1 if c2 else None
        values = [row[first:last] for row in sheet.visible()[(r1 or 1) - 1:r2]]
        out = {"range": where, "majorDimension": "ROWS"}
        return {**out, "values": values} if values else out


PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Fake Google</title><style>
body{font:15px/1.4 system-ui,sans-serif;margin:24px;color:#1d2330;background:#f6f7f9}h1{font-size:21px}h2{font-size:16px}
table{border-collapse:collapse;background:#fff;margin-bottom:20px}td,th{border:1px solid #d5dae1;padding:5px 9px;text-align:left}
th{background:#eef1f5}.none{color:#8a93a3}</style></head><body>
<h1>Fake Google: what is stored right now</h1><p>Fictional data. Not Google, no email is sent.</p>%s</body></html>"""


def table(headers: list[str], rows: list[list]) -> str:
    def cells(tag: str, values: list) -> str:
        return "<tr>" + "".join(f"<{tag}>{html.escape(str(v))}</{tag}>" for v in values) + "</tr>"
    empty = "" if rows else f'<tr><td class="none" colspan="{len(headers)}">nothing here</td></tr>'
    return "<table>" + cells("th", headers) + "".join(cells("td", r) for r in rows) + empty + "</table>"


def page(only: str | None) -> str:
    out = []
    for name, s in WORLD.sheets.items():
        if only and not name.endswith(only):
            continue
        rows = s.visible() or [[]]
        out.append(f"<h2>Spreadsheet: {name}</h2>" + table(rows[0], [r + [""] * (len(rows[0]) - len(r)) for r in rows[1:]]))
    out.append("<h2>Email drafts</h2>" + table(["To", "Subject"], [[d["to"], d["subject"]] for d in WORLD.drafts]))
    return PAGE % "".join(out)


class Control(Handler):
    def handle_request(self, method: str) -> None:
        raw = self.body()
        url = urlsplit(self.path)
        try:
            data = json.loads(raw) if raw else {}
            with WORLD.lock:
                self.act(method, url.path, parse_qs(url.query), data)
        except (KeyError, ValueError, TypeError) as e:
            self.send(400, {"error": f"{type(e).__name__}: {e}"})

    def act(self, method: str, path: str, query: dict, data: dict) -> None:
        if (method, path) == ("GET", "/"):
            self.send(200, page(query.get("only", [None])[0]), "text/html; charset=utf-8")
        elif (method, path) == ("GET", "/health"):
            self.send(200, {"ok": True})
        elif (method, path) == ("GET", "/state"):
            self.send(200, WORLD.state())
        elif (method, path) == ("POST", "/reset"):
            WORLD.reset()
            self.send(200, {"ok": True})
        elif (method, path) == ("POST", "/faults"):
            if data["op"] not in OPS or data["mode"] not in MODES:
                raise ValueError(f"op must be one of {sorted(OPS)}, mode one of {sorted(MODES)}")
            WORLD.faults.append({"op": data["op"], "mode": data["mode"], "sheet": data.get("sheet"),
                                 "match": data.get("match", ""), "skip": int(data.get("skip", 0)),
                                 "times": int(data.get("times", 1)), "status": int(data.get("status", 503)),
                                 "seen": 0, "fired": 0})
            self.send(200, WORLD.faults[-1])
        elif (method, path) == ("POST", "/rename-column"):
            header = WORLD.sheets[data["sheet"]].rows[0]
            header[header.index(data["from"])] = data["to"]
            self.send(200, {"headers": header})
        else:
            self.send(404, {"error": "unknown control path"})


def make_certificates(ca_out: Path) -> ssl.SSLContext:
    """New CA and server certificate on every start. Only the public CA certificate leaves this container."""
    tmp = Path(tempfile.mkdtemp())

    def openssl(*args: str) -> None:
        subprocess.run(["openssl", *args], cwd=tmp, check=True, capture_output=True)

    openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "30", "-keyout", "ca.key", "-out", "ca.pem",
            "-subj", "/CN=Fake Google demo CA", "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "tls.key", "-out", "tls.csr", "-subj", f"/CN={HOSTS[0]}")
    (tmp / "ext").write_text("basicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\nsubjectAltName="
                             + ",".join(f"DNS:{h}" for h in HOSTS) + "\n")
    openssl("x509", "-req", "-in", "tls.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial",
            "-days", "30", "-extfile", "ext", "-out", "tls.pem")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp / "tls.pem", tmp / "tls.key")
    ca_out.parent.mkdir(parents=True, exist_ok=True)
    ca_out.write_bytes((tmp / "ca.pem").read_bytes())
    ca_out.chmod(0o644)
    shutil.rmtree(tmp)
    return context


class TLSServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, handler, context: ssl.SSLContext):
        self.context = context
        super().__init__(address, handler)

    def finish_request(self, request, client_address):
        # Handshake in the connection's own thread, so one slow client cannot block the others.
        try:
            tls = self.context.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError) as e:
            print(f"TLS handshake failed: {e}", flush=True)
            return
        try:
            self.RequestHandlerClass(tls, client_address, self)
        except (ssl.SSLError, OSError):
            pass
        finally:
            tls.close()


def main() -> None:
    tls_port, control_port = int(os.environ.get("TLS_PORT", 443)), int(os.environ.get("CONTROL_PORT", 8080))
    context = make_certificates(Path(os.environ.get("CA_FILE", "/ca/ca.pem")))
    google = TLSServer(("0.0.0.0", tls_port), Google, context)
    threading.Thread(target=google.serve_forever, daemon=True).start()
    print(f"fake Google on :{tls_port}, control on :{control_port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", control_port), Control).serve_forever()


if __name__ == "__main__":
    main()

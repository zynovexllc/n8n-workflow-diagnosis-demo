"""Contract tests for the fake Google service. They need Python and openssl only: no n8n, no Docker.

Each test sends the same HTTP calls, in the same order, as n8n 3.7.6's own Google Sheets and Gmail nodes.
Passing here says the fake behaves as described. It says nothing about the workflows.

    python3 -m unittest discover -s tests -v
"""

import base64
import http.client
import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote

SERVER = Path(__file__).resolve().parent.parent / "fake_google" / "server.py"
TOKEN = {"Authorization": "Bearer fake-access-token", "Content-Type": "application/json"}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Redirected(http.client.HTTPSConnection):
    """Connects to the local fake but asks for, and verifies, the real Google host name."""

    def connect(self):
        sock = socket.create_connection(("127.0.0.1", FakeGoogle.tls_port), 10)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class FakeGoogle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        FakeGoogle.tls_port, cls.control_port = free_port(), free_port()
        cls.tmp = tempfile.TemporaryDirectory()
        ca = Path(cls.tmp.name) / "ca.pem"
        env = {**os.environ, "TLS_PORT": str(cls.tls_port), "CONTROL_PORT": str(cls.control_port), "CA_FILE": str(ca)}
        cls.server = subprocess.Popen([sys.executable, str(SERVER)], env=env, stdout=subprocess.DEVNULL)
        for _ in range(100):
            try:
                cls.control("GET", "/health")
                break
            except OSError:
                time.sleep(0.1)
        cls.tls = ssl.create_default_context(cafile=str(ca))

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        cls.server.wait()
        cls.tmp.cleanup()

    @classmethod
    def control(cls, method, path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{cls.control_port}{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None)
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read()) if "json" in r.headers["Content-Type"] else r.read().decode()

    def setUp(self):
        self.control("POST", "/reset")

    def google(self, method, path, body=None, host="sheets.googleapis.com", headers=TOKEN):
        c = Redirected(host, context=self.tls, timeout=10)
        try:
            c.request(method, path, json.dumps(body) if body is not None else None, headers)
            r = c.getresponse()
            return r.status, json.loads(r.read())
        finally:
            c.close()

    def sheet(self, name="after"):
        return self.control("GET", "/state")["sheets"][f"demo-sheet-{name}"]["rows"]

    def append(self, values, name="after"):
        """The Append / Append or Update calls: info, read, add a grid row, write the row."""
        base = f"/v4/spreadsheets/demo-sheet-{name}"
        _, info = self.google("GET", f"{base}?fields=sheets.properties")
        self.assertEqual(info["sheets"][0]["properties"]["title"], "Enquiries")
        tab = quote("'Enquiries'")
        _, seen = self.google("GET", f"{base}/values/{tab}?valueRenderOption=FORMATTED_VALUE")
        row = len(seen["values"]) + 1
        status, answer = self.google("POST", f"{base}:batchUpdate", {"requests": [
            {"appendDimension": {"sheetId": "0", "dimension": "ROWS", "length": 1}}]})
        if status != 200:
            return status, answer
        where = quote(f"Enquiries!{row}:{row}")
        return self.google("PUT", f"{base}/values/{where}?valueInputOption=RAW",
                           {"range": f"Enquiries!{row}:{row}", "values": [values]})

    def draft(self, to, subject, text):
        m = EmailMessage()
        m["To"], m["Subject"] = to, subject
        m.set_content(text)
        raw = base64.urlsafe_b64encode(m.as_bytes()).decode().rstrip("=")
        return self.google("POST", "/gmail/v1/users/me/drafts", {"message": {"raw": raw}}, host="www.googleapis.com")

    ROW = ["Q-1", "2030-01-01", "Priya Nair", "priya.nair@example.com", "555-0103", "Studio", "Saved, email still to do"]

    def test_append_then_mark(self):
        self.assertEqual(self.append(self.ROW)[0], 200)
        self.assertEqual(self.sheet()[0]["Status"], "Saved, email still to do")
        status, _ = self.google("POST", "/v4/spreadsheets/demo-sheet-after/values:batchUpdate",
                                {"valueInputOption": "RAW", "data": [{"range": "Enquiries!G2", "values": [["Sales emailed"]]}]})
        self.assertEqual(status, 200)
        rows = self.sheet()
        self.assertEqual((len(rows), rows[0]["Status"], rows[0]["Name"]), (1, "Sales emailed", "Priya Nair"))

    def test_trailing_empty_cells_are_left_out(self):
        self.append(["2030-01-01", "Grace Lin", "", "555-0105", ""], "before")
        tab = quote("'Enquiries'")
        _, seen = self.google("GET", f"/v4/spreadsheets/demo-sheet-before/values/{tab}")
        self.assertEqual(seen["values"][1], ["2030-01-01", "Grace Lin", "", "555-0105"])

    def test_draft_is_decoded_and_answered_like_gmail(self):
        status, answer = self.draft("sales@example.com", "New enquiry: Tom Becker", "Name: Tom Becker\nPhone: 555-0106")
        self.assertEqual((status, answer["message"]["labelIds"]), (200, ["DRAFT"]))
        d = self.control("GET", "/state")["drafts"][0]
        self.assertEqual((d["to"], d["subject"]), ("sales@example.com", "New enquiry: Tom Becker"))
        self.assertIn("Phone: 555-0106", d["body"])

    def test_draft_keeps_every_recipient_and_unfolds_a_long_subject(self):
        subject = "ACTION NEEDED: enquiry from Sam Whitfield (Q-42102EC3A8)"
        raw = ("To: owner@example.com\r\nCc: a@example.com\r\nBcc: b@example.com\r\n"
               f"Subject: {subject.replace(' (', chr(13) + chr(10) + ' (')}\r\n\r\nText\r\n")
        self.google("POST", "/gmail/v1/users/me/drafts",
                    {"message": {"raw": base64.urlsafe_b64encode(raw.encode()).decode()}}, host="www.googleapis.com")
        d = self.control("GET", "/state")["drafts"][0]
        self.assertEqual((d["to"], d["cc"], d["bcc"], d["subject"]),
                         ("owner@example.com", "a@example.com", "b@example.com", subject))

    def test_reject_stores_nothing_and_fires_once(self):
        self.control("POST", "/faults", {"op": "sheets.write", "mode": "reject", "match": "Priya"})
        status, answer = self.append(self.ROW)
        self.assertEqual((status, answer["error"]["status"]), (503, "UNAVAILABLE"))
        self.assertEqual(self.sheet(), [])
        self.assertEqual(self.append(self.ROW)[0], 200)
        self.assertEqual(self.control("GET", "/state")["faults"][0]["fired"], 1)

    def test_lost_reply_stores_the_row_but_never_answers(self):
        self.control("POST", "/faults", {"op": "sheets.write", "mode": "lost_reply", "match": "Priya"})
        with self.assertRaises((http.client.HTTPException, OSError)):
            self.append(self.ROW)
        self.assertEqual(len(self.sheet()), 1)

    def test_lost_reply_on_a_draft(self):
        self.control("POST", "/faults", {"op": "gmail.draft", "mode": "lost_reply", "match": "Tom"})
        with self.assertRaises((http.client.HTTPException, OSError)):
            self.draft("sales@example.com", "New enquiry: Tom Becker", "Name: Tom Becker")
        self.assertEqual(len(self.control("GET", "/state")["drafts"]), 1)

    def test_faults_can_skip_and_can_be_limited_to_one_sheet(self):
        self.control("POST", "/faults", {"op": "sheets.write", "mode": "reject", "sheet": "demo-sheet-after", "skip": 1})
        self.assertEqual(self.append(["x"], "before")[0], 200)
        self.assertEqual([self.append(self.ROW)[0] for _ in range(3)], [200, 503, 200])

    def test_renamed_column_is_what_the_next_read_returns(self):
        self.control("POST", "/rename-column", {"sheet": "demo-sheet-after", "from": "Phone", "to": "Telephone"})
        tab = quote("'Enquiries'")
        _, seen = self.google("GET", f"/v4/spreadsheets/demo-sheet-after/values/{tab}")
        self.assertIn("Telephone", seen["values"][0])
        self.assertNotIn("Phone", seen["values"][0])

    def test_rename_of_a_missing_column_is_refused(self):
        with self.assertRaises(urllib.error.HTTPError):
            self.control("POST", "/rename-column", {"sheet": "demo-sheet-after", "from": "Nope", "to": "X"})

    def test_wrong_token_gets_401_and_the_token_endpoint_answers(self):
        status, _ = self.google("GET", "/v4/spreadsheets/demo-sheet-after", headers={"Authorization": "Bearer other"})
        self.assertEqual(status, 401)
        status, answer = self.google("POST", "/token", {}, host="oauth2.googleapis.com", headers={})
        self.assertEqual((status, answer["access_token"]), (200, "fake-access-token"))

    def test_unknown_sheet_tab_and_endpoint_are_errors(self):
        self.assertEqual(self.google("GET", "/v4/spreadsheets/other")[0], 404)
        self.assertEqual(self.google("GET", "/v4/spreadsheets/demo-sheet-after/values/Other")[0], 400)
        self.assertEqual(self.google("POST", "/gmail/v1/users/me/messages/send", {}, host="www.googleapis.com")[0], 404)

    def test_errors_nobody_asked_for_are_recorded_separately(self):
        self.control("POST", "/faults", {"op": "sheets.write", "mode": "reject"})
        self.append(self.ROW)
        self.assertEqual(self.control("GET", "/state")["errors"], [])
        self.assertEqual(self.google("POST", "/v4/spreadsheets/demo-sheet-after:batchUpdate", {})[0], 400)
        self.assertEqual(len(self.control("GET", "/state")["errors"]), 1)

    def test_chunked_request_bodies_are_read(self):
        c = Redirected("sheets.googleapis.com", context=self.tls, timeout=10)
        body = json.dumps({"range": "Enquiries!2:2", "values": [self.ROW]}).encode()
        c.request("PUT", "/v4/spreadsheets/demo-sheet-after/values/Enquiries!2:2", iter([body[:20], body[20:]]),
                  TOKEN, encode_chunked=True)
        self.assertEqual(c.getresponse().status, 200)
        c.close()
        self.assertEqual(self.sheet()[0]["Name"], "Priya Nair")

    def test_unsigned_host_names_fail_certificate_checks(self):
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.google("GET", "/", host="example.com")

    def test_page_escapes_what_visitors_typed(self):
        self.append(["2030-01-01", "<script>x</script>"], "before")
        self.assertNotIn("<script>", self.control("GET", "/"))


if __name__ == "__main__":
    unittest.main()

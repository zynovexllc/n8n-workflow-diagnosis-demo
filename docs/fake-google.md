# The fake Google

`fake_google/server.py` imitates the few calls that n8n's Google Sheets and Gmail nodes make in these
two workflows. It exists so that the tests need no account and can cause accidents on demand.

## How n8n is connected to it

The workflows use n8n's **normal Google nodes**. Nothing in them is changed for the tests except the
values you would change too: spreadsheet, tab, credentials, and a webhook path per version.

1. In the Docker network `google`, the names `sheets.googleapis.com`, `gmail.googleapis.com`,
   `www.googleapis.com` and `oauth2.googleapis.com` are aliases of the fake.
2. When it starts, the fake creates its own certificate authority. Only the public certificate goes to
   n8n, through a shared volume and `NODE_EXTRA_CA_CERTS`. The private key stays in the container and
   disappears with it; there is none in this repository.
3. n8n gets a made-up OAuth token that only the fake accepts.
4. The network is internal, so during the suite a call cannot reach the real Google. The hand-driven
   demo (`compose.demo.yml`) adds a second network to publish its ports, and that one can.

## Causing accidents

The control API listens on port 8080 (`localhost:18080` in the demo).

| Call | Effect |
|---|---|
| `GET /` | page with sheets and drafts; `?only=before` or `?only=after` |
| `GET /state` | everything as JSON: rows, drafts, faults and how often they fired, requests, errors |
| `POST /reset` | empty sheets, no drafts, no faults |
| `POST /faults` | arm a fault, see below |
| `POST /rename-column` | `{"sheet":"demo-sheet-after","from":"Phone","to":"Telephone"}` |

```json
{"op": "sheets.write", "mode": "lost_reply", "match": "Priya Nair", "times": 1}
```

| Field | Meaning |
|---|---|
| `op` | `sheets.read` (values), `sheets.grid` (adding an empty row), `sheets.write` (writing the row), `sheets.update` (marking it), `gmail.draft` |
| `mode` | `reject`: answer with an error and store nothing. `lost_reply`: store it, then cut the connection without an answer |
| `match` | only requests containing this text |
| `sheet` | only this sheet |
| `times`, `skip` | how often to fire (default 1), and how many matching requests to let through first |
| `status` | HTTP status for `reject` (default 503) |

## Differences from the real thing

| | Real Google nodes and services | Here |
|---|---|---|
| Sign-in | OAuth consent, scopes, tokens that expire or are revoked | a fixed token; consent and permissions are not imitated |
| Quotas | for example 60 read requests a minute per user | none, so the fake cannot show a quota problem |
| Endpoints | the full APIs | only what these workflows call; anything else is a 404 and fails the test |
| Sheets | formats, formulas, number and date conversion, filters, protected ranges | plain values in a 1,000 x 26 grid, one tab |
| Concurrency | many editors and Google's own consistency rules | one process with a lock |
| Gmail | mailbox, threads, labels, sending, delivery | drafts are decoded and listed; nothing can be sent |
| Timing | network delays, slow answers, partial outages | immediate answers; a lost reply is a cut connection, not a long time-out |
| Storage | permanent | memory only |

The request formats were taken from the source of the nodes in n8n 3.7.6 and are checked by
`python3 -m unittest discover -s tests` (needs Python and `openssl`, not n8n). A different n8n version may
call Google differently; then the fake has to be checked again. Passing here is not proof for real
Google. That is what [reports/real-google.md](../reports/real-google.md) is for.

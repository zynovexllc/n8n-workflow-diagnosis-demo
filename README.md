# n8n workflow diagnosis: lost, duplicated and silently dropped enquiries

[![test](https://github.com/zynovexllc/n8n-workflow-diagnosis-demo/actions/workflows/test.yml/badge.svg)](https://github.com/zynovexllc/n8n-workflow-diagnosis-demo/actions/workflows/test.yml)

A website form feeds an n8n workflow that saves each enquiry to Google Sheets and emails the sales
team. It looks healthy, every run is green, and yet enquiries go missing, some are handled twice, and
nobody is told. This repository contains that workflow **before** and **after** the repair, and
automated tests that run both in real n8n: the version before has to show each fault, the version
after has to survive the same accident.

> Independent demo with a fictional company and made-up data. Not a client project.

## Evidence

| What was run | Result |
|---|---|
| Automated suite, real n8n against the fake Google | Version before the repair behaves as described, faults included: [10 of 10](reports/acceptance.md) tests. Version after: [12 of 12](reports/acceptance.md) tests. n8n 3.7.6, 2026-12-31 |
| Real Google, before: the sheet refuses one save | [11 of 12 saved; a $24,000 enquiry gone; run reports success](reports/real-google.md#before-the-repair) |
| Real Google, before: Gmail refuses one draft | [12 rows, 11 drafts; sales never hears of a $21,000 enquiry; run reports success](reports/real-google.md#before-the-repair) |
| Real Google, before: the row is stored but the reply is lost | [12 rows, 11 drafts; sales is not told; run reports success](reports/real-google.md#before-the-repair) |
| Real Google, before: the same 12 submissions sent again | [24 rows, 24 drafts](reports/real-google.md#before-the-repair) |
| Real Google, before: a column is renamed | [0 rows, 0 drafts; run reports success](reports/real-google.md#before-the-repair) |
| Real Google, after: one save refused, one draft refused, or one save's reply lost; then all 12 sent again | [10 rows, 10 drafts for 10 different enquiries](reports/real-google.md#after-the-repair) |
| Real Google, after: a column is renamed | [12 alerts for 12 submissions; all 3 runs marked failed](reports/real-google.md#after-the-repair) |
| Real Google, after: what still goes wrong | [1 extra draft in 2 scenarios](reports/real-google.md#after-the-repair) |

The two kinds of evidence are separate on purpose. The automated suite is repeatable by anyone but
talks to a fake. The runs on real Google Sheets and real Gmail drafts were started by hand, most
scenarios only once, and **no email was sent**. How the faults were found and what was changed:
[docs/diagnosis.md](docs/diagnosis.md).

## The two versions

| | Before | After |
|---|---|---|
| The sheet refuses a save | skips to the next enquiry | waits 25 s, tries again |
| Gmail refuses an email | carries on as if it had worked | waits 25 s, tries again |
| The same enquiry arrives again | second row, second email | recognised by its enquiry number, skipped |
| It still fails after 45 s | nobody knows, run is green | a person gets the full enquiry by email, run is red |

```mermaid
flowchart TB
    subgraph BEFORE [Before]
        direction LR
        A1([Website form]) --> A2[Save to spreadsheet] --> A3[Email the sales team] --> A4([Green run])
        A2 -. "error: skip it" .-> A4
        A3 -. "error: ignore it" .-> A4
    end
    subgraph AFTER [After]
        direction LR
        B1([Website form]) --> B2[Give it an<br/>enquiry number] --> B3{Seen before?}
        B3 -->|done| B8([Green run])
        B3 -->|new| B4[Save to spreadsheet] --> B5[Email the sales team] --> B6[Mark as emailed] --> B8
        B3 -->|"saved, not emailed"| B5
        B3 & B4 & B5 & B6 -. error .-> B7{Tried for 45 s?}
        B7 -->|no: wait 25 s| B3
        B7 -->|yes| B9[Alert a person] --> B10([Red run])
    end
    BEFORE ~~~ AFTER
```

<!-- media:start -->
![Before the repair: the spreadsheet refuses one save, the run is green, the enquiry is gone](docs/media/recording-before.gif)

[Full recording, before the repair (WebM)](docs/media/recording-before.webm)

![After the repair: the same accident, the second try works and the enquiry is saved](docs/media/recording-after.gif)

[Full recording, after the repair (WebM)](docs/media/recording-after.webm)

![Workflow before the repair](docs/media/canvas-before.png)

![Workflow after the repair](docs/media/canvas-after.png)
<!-- media:end -->

## Run it

You need Docker with Compose v2. No accounts, no keys, no `.env` file.

```bash
docker compose run --rm acceptance
```

That starts an empty n8n 3.7.6 and the fake Google, imports both workflows, runs 22 tests and writes
`reports/acceptance.md` and `reports/acceptance.json`. The repaired version really waits between
attempts, so the whole suite takes about 17 minutes. Clean up with `docker compose down -v`.

To look at the workflows in the n8n editor and break things by hand:

```bash
docker compose -f docker-compose.yml -f compose.demo.yml up --wait n8n
# http://localhost:5678   n8n; it asks for a local owner account the first time
# http://localhost:18080  the fake sheets and the drafts

# the sheet refuses the next save, then a visitor sends the form to both versions
curl -X POST localhost:18080/faults -d '{"op":"sheets.write","mode":"reject","match":"Ruth Adler"}'
for v in before after; do
  curl -X POST localhost:5678/webhook/demo-enquiry-$v -H 'Content-Type: application/json' \
    -d '{"name":"Ruth Adler","email":"ruth.adler@example.com","phone":"555-0110","message":"Reading room"}'
done
```

A fault fires once by default, so in this example only the version called first is hit; add
`"sheet":"demo-sheet-after"` to aim it. All switches: [docs/fake-google.md](docs/fake-google.md).

**With your own Google account:** import a file from `workflows/` into your n8n, choose your
spreadsheet and credentials in the Google nodes, and give the sheet these column names:

- before: `Received, Name, Email, Phone, Message`
- after: `Enquiry ID, Received, Name, Email, Phone, Message, Status`

Set `N8N_CONCURRENCY_PRODUCTION_LIMIT=1` for the repaired version (see the limits below). The email
steps create drafts; change them to *Send* when you want real emails.

## How the tests work

```mermaid
flowchart LR
    T[tests/run.mjs] -->|"n8n CLI, webhook"| N[n8n 3.7.6<br/>both workflows]
    T -->|"set a fault, read the result"| C
    N -->|"unchanged Google Sheets<br/>and Gmail nodes, TLS"| F
    subgraph FAKE [fake_google/server.py]
        F["sheets / gmail / www / oauth2<br/>.googleapis.com :443"]
        C[control API :8080]
    end
    T --> R[reports/acceptance.md]
```

- **One rule, both versions.** Each requirement in [tests/checks.mjs](tests/checks.mjs) is written once.
  The version before must break it, the version after must keep it. A test also fails if its fault
  never fired or the fake saw an unexpected error.
- **Every enquiry, after every run.** [tests/scenarios.mjs](tests/scenarios.mjs) says how many rows,
  emails and alerts each enquiry must have. Where the same 12 submissions are sent twice, the sheet
  and the drafts are read after each run, so a resend cannot hide what the first run lost. The report
  lists both readings, enquiry by enquiry.
- **Right person, right number.** An email counts only if its one recipient is exactly the expected
  address, with nobody in copy, and the whole subject line, enquiry number included, must match.
- **What n8n reported counts too.** Each test names the exit code or execution status it expects.
  "Nobody knows" needs a run that says success; a crash does not pass for it.
- **The judge is tested as well.** [tests/test_judge.mjs](tests/test_judge.mjs) hands it wrong outcomes,
  such as a crashed run, an enquiry that only the resend saved, or an email to a similar address, and
  checks that it rejects them.
- **n8n's own Google nodes, not replacements.** Inside the Docker network Google's host names lead to
  the fake. The network has no route to the internet during the suite.
- **What is covered:** a refused save, a refused email, a reply lost after the row was stored, a
  second submission, a double click, a renamed column, Gmail refusing for good, and the three known
  weaknesses of the repaired version.

GitHub Actions runs the whole suite from nothing on every push
([.github/workflows/test.yml](.github/workflows/test.yml)).

## Honest limits

What the repaired version does not do:

- **A repeated email is still possible.** If Gmail creates the email but its answer is lost, or the row
  cannot be marked afterwards, sales gets a second email with the same enquiry number. Better twice
  than never, but it is not exactly once.
- **Enquiries are handled one at a time.** The lookup and the save are two steps, so two identical forms
  at the same moment could both be "new". `N8N_CONCURRENCY_PRODUCTION_LIMIT=1` prevents that, for the
  whole n8n instance. The price: each new enquiry takes at least 8 seconds, a failing one about a
  minute, and a visitor who sends the form meanwhile waits that long for the reply. That suits a small
  business, not a busy site; there, use a database with a unique key.
- **If Gmail refuses everything, the alert fails too.** The red run in n8n is then the only sign. A
  second channel would close that gap.
- **It does not catch up by itself.** An enquiry that ended in an alert is for a person to handle.
- **"The same enquiry" means the same name, email, phone and message**, ignoring capitals and extra
  spaces. One changed word makes it a new enquiry.

What has not been tested:

- on real Google: the website form entry, delivery of an actual email, two enquiries at once;
- n8n versions other than 3.7.6, queue mode, several n8n workers, n8n Cloud;
- spam, attachments, very long messages, large sheets, or weeks of continuous use.

## Layout

| Path | Content |
|---|---|
| `workflows/` | both versions, importable into n8n, with placeholders for sheet and credentials |
| `fake_google/server.py` | the stand-in for Sheets, Gmail and OAuth; Python standard library only |
| `tests/` | acceptance suite, scenarios, requirements, report writer; tests of the judge and of the fake |
| `reports/` | generated acceptance report; separate report of the runs on real Google |
| `docs/` | diagnosis, how the fake differs from Google, media |
| `capture/` | screenshots with Playwright; captioned recordings as WebM and GIF |
| `scripts/` | repository checks; fills the generated parts of this README |

## License

MIT, see [LICENSE](LICENSE).

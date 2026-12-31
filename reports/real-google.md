# Runs on real Google Sheets and real Gmail drafts

Written by hand from the recorded results. This is not the automated suite; that one uses a fake and reports in
[acceptance.md](acceptance.md).

| | |
|---|---|
| Date | 31 December 2026 (UTC) |
| n8n | 3.7.6, the same image digest as in `docker-compose.yml` |
| Services | a real Google spreadsheet and a real Gmail mailbox, both used only for tests |
| Started by | **hand**, through the *Start test* step with its 12 submissions. The website form was not used |
| Emails | **none sent.** The email steps create drafts, addressed to `example.com` |
| Faults | caused on purpose by a proxy between n8n and Google: one chosen write was refused, or carried out and its reply dropped |
| Counting | rows and drafts were read back from Google after each run, not taken from the workflow |

"Runs" is how often the workflow was started in that scenario. In a second run the same 12 submissions are sent again.
The 12 submissions contain 10 different enquiries. "12, then 24" means 12 after the first run and 24 after the second.

## Before the repair

| Scenario | Runs | Rows | Drafts to sales | What it means |
|---|---|---|---|---|
| Nothing goes wrong | 1 | 12 | 12 | 2 repeats saved and emailed as well |
| All 12 sent again | 2 | 12, then 24 | 12, then 24 | everything doubled |
| The sheet refuses one save | 1 | 11 | 11 | Priya Nair ($24,000) is lost; run reports success |
| Gmail refuses one draft | 1 | 12 | 11 | sales never hears of Tom Becker ($21,000); run reports success |
| The sheet stores a row, its reply is lost | 1 | 12 | 11 | Priya Nair is in the sheet, sales is not told; run reports success |
| The Phone column is renamed | 1 | 0 | 0 | everything is lost; run reports success |

## After the repair

| Scenario | Runs | Rows | Drafts to sales | What it means |
|---|---|---|---|---|
| Nothing goes wrong, then all sent again | 2 | 10, then 10 | 10, then 10 | one row and one draft per enquiry |
| The sheet refuses one save, then all sent again | 2 | 10, then 10 | 10, then 10 | repaired by the second attempt |
| Gmail refuses one draft, then all sent again | 2 | 10, then 10 | 10, then 10 | repaired by the second attempt |
| The sheet stores a row, its reply is lost, then all sent again | 2 | 10, then 10 | 10, then 10 | recognised, no second row |
| Gmail stores a draft, its reply is lost, then all sent again | 2 | 10, then 10 | 11, then 11 | **one extra draft**, same enquiry number |
| Marking a row as emailed is refused once, then all sent again | 2 | 10, then 10 | 11, then 11 | **one extra draft**, same enquiry number |
| The Phone column is renamed, and the first alert is refused too | 3, with 4 submissions each | 0 | 0 | 12 alerts to the owner; all 3 runs marked as failed |

In the six two-run scenarios above, all 10 enquiries had their row and their draft after the first run already; the second run
added nothing. This was checked enquiry by enquiry, by enquiry ID, in the recorded readings.

## Which files were run

- The two lost-reply rows for the sheet were run with the workflow files in this repository; only the spreadsheet and
  credential placeholders were filled in. (The scenario had passed before on the repaired version as well.)
- The other scenarios were run earlier the same day. A field-by-field comparison with the files here shows no difference
  except the workflow id, the display names of the credentials, and those placeholders.

## Runs that are not counted

- Two runs hit Google's limit of 60 read requests a minute and were repeated with more time in between.
- One run of the renamed column was stopped by a 300-second limit. It was repeated in three parts, hence the 3 runs above.
- One run was cancelled because the fault had been aimed at the wrong request.
- Two lost-reply runs, one per version, had the right rows and drafts but failed a check that the imported workflow equals the
  submitted one: n8n had replaced the display names of the credentials. The version before was run again with the matching names and
  passed every check. The version after was not run again; its count above comes from that run and from the earlier one that passed.

## Not tested on real Google

The website form, delivery of an actual email, two enquiries at the same moment, repeated failure to mark a row, a resend after days, and the text of the
alert emails (their number and subject were read back, not the body).

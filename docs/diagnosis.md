# Diagnosis and repair

The fictional company builds garden rooms. Its form sends name, email, phone and message to n8n. The
owner's complaint: "Some enquiries never reach us, some reach us twice, and n8n says everything is fine."

The test batch has 12 submissions: 10 different enquiries and 2 repeats. One repeat is identical, the
other differs only in capitals and a trailing space.

## What was wrong

| Symptom | Cause in `demo-enquiries-before.json` | How to see it |
|---|---|---|
| Enquiries get lost | *Save to spreadsheet* sends its error branch straight back to the loop, so the enquiry is skipped. *Email the sales team* is set to continue on error. | refuse one save or one draft |
| Enquiries are handled twice | Nothing identifies an enquiry; every arrival is appended and emailed. | send the batch twice |
| Nobody knows | Both errors are swallowed, so the execution ends as a success and no one is told. | rename a column: nothing is saved and the run is green |

A lost reply is the awkward case: Google stores the row, but the answer never arrives. n8n sees an
error, so the version before drops the email although the row exists. Blindly trying again would add a
second row.

## What was changed

1. **An enquiry number.** `Q-` plus the first 10 hex digits of a SHA-256 over name, email, phone and
   message, in lower case with spaces collapsed. The same enquiry always gets the same number.
2. **Look first, then act.** The sheet is searched for that number. New: save and email. Saved but not
   emailed: only email. Marked *Sales emailed*: skip.
3. **Every error leads somewhere.** Wait 25 seconds and start again *from the lookup*, which is what
   makes a lost reply harmless for the sheet. Once an enquiry is older than 45 seconds, stop trying.
4. **A person is told.** The alert contains the failed step, the reason and the full enquiry. After the
   batch the run is marked as failed, so it also shows in n8n's execution list.

The 8-second pause after each new enquiry keeps the test batch below Google's limit of 60 read requests
a minute per user.

## What was deliberately left alone

Same nodes for Sheets and Gmail, same sheet, same email text apart from the enquiry number in the
subject. No Code nodes, no community nodes, no extra database.

What the repair does not solve is listed under [Honest limits](../README.md#honest-limits).

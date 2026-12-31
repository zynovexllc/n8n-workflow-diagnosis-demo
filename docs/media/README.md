# Screenshots and recordings

This folder holds pictures only after a capture run has produced them. Expected files:

| File | Shows |
|---|---|
| `canvas-before.png` | the workflow before the repair, in the n8n editor |
| `canvas-after.png` | the workflow after the repair, in the n8n editor |
| `recording-before.webm` | the sheet refuses one save; the enquiry is gone and the run is green |
| `recording-after.webm` | the same accident; the enquiry is saved on the second attempt |

GitHub Actions creates them on every push (job `capture`, artifact `media`). Starting the workflow by hand
with **commit_results** ticked puts them here and into the README, provided every test passed.

Locally:

```bash
docker compose -f docker-compose.yml -f compose.demo.yml run --rm --build capture
```

[capture/capture.py](../../capture/capture.py) keeps a recording only if the fault fired and the enquiry ended
up where the recording says it does. Nothing here is drawn or edited by hand.

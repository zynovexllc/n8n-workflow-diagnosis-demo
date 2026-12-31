# Screenshots and recordings

This folder holds pictures only after a capture run has produced them. Expected files:

| File | Shows |
|---|---|
| `canvas-before.png` | the workflow before the repair, in the n8n editor |
| `canvas-after.png` | the workflow after the repair, in the n8n editor |
| `recording-before.gif` | the sheet refuses one save; the enquiry is gone and the run is green. Short, for the README |
| `recording-before.webm` | the same, full length |
| `recording-after.gif` | the same accident; the enquiry is saved on the second attempt. Short, for the README |
| `recording-after.webm` | the same, full length |

GitHub Actions creates them on every push (job `capture`, artifact `media`). Starting the workflow by hand
with **commit_results** ticked puts them here and into the README, provided every test passed.

Locally:

```bash
docker compose -f docker-compose.yml -f compose.demo.yml run --rm --build capture
```

## What is real and what is added

- **The pictures are real.** A recording is a series of browser screenshots of n8n and of the fake Google page, taken
  while the workflow runs. Page loads and the moments between scenes are left out.
- **Added by [film.py](../../capture/film.py):** the caption line, the coloured frame and label around the step in question,
  and the speed mark. While the repaired workflow waits, the recording runs at 10x speed and says so, next to
  the real seconds since the form was sent. The GIFs also cut the still scenes shorter. Nothing is edited by hand.
- **Captions are checked.** [capture.py](../../capture/capture.py) shows one only after the fake Google and n8n have
  confirmed it: the save was refused once, the run ended as a success, the enquiry is missing or stored.
- **n8n's "Production Checklist" is closed first.** Before and after every picture the script checks that it is not
  visible. On the canvas it also checks that nothing covers the note, *Website form* and *Start test*.
- **GIF limits:** 20 seconds and 5 MB each.

If any of these checks fails, the capture fails and leaves no picture behind.

# Voiceline · a singing coach that listens

A browser singing coach: import a score, play it back as melody + accompaniment, transpose by octave or semitone, and sing along while the app tracks your pitch and timing live and coaches you afterwards.

## Features
- Import MusicXML / .mxl / MIDI, or **PDF / photos of printed sheet music** (local OMR with [homr](https://github.com/liebharc/homr); Chinese and English lyrics read with [RapidOCR](https://github.com/RapidAI/RapidOCR) and matched to notes by their position on the page; no API key, fully offline after first run)
- **Jianpu (numbered notation)** sheets are read too, including guitar-tab sheets with a jianpu melody line: digits, octave dots, duration underlines, dashes, ties, `1=E` key and tempo come from image analysis (`jianpu.py`), lyrics from OCR
- The part that carries lyrics is picked as the melody to sing; other parts become the accompaniment (auto chords if the score has none)
- Transpose ±octave / ±semitone, tempo 40–160 %, bar-range looping, metronome
- Live pitch detection (YIN) on a scrolling piano roll with movable-do (solfège) labels; octave-tolerant scoring
- Per-take score: pitch accuracy, sharp/flat tendency, early/late entries, rushing/dragging, per-bar heat map, coaching tips (read aloud via browser speech)
- Computer-keyboard piano (A–; white keys, W E T Y U O P black keys, Z/X octave)

## Run
```bash
python3 server.py 5173      # then open http://localhost:5173 in Chrome
```
Needs [uv](https://docs.astral.sh/uv/) for PDF/photo import (models download on first use).

## Progress over weeks (Databricks)

Every finished take is logged with its pitch accuracy and rhythm score, and the Progress chart at the bottom of the page shows the weekly averages.

- With no setup, takes are kept in the browser (localStorage). Until you have sung two takes the chart shows sample data, labelled as such.
- With Databricks, `server.py` also writes each take to a table through the SQL Statement Execution API, and the chart reads from that table.
  Create `databricks.json` next to `server.py` (it is git-ignored) and restart the server:

  ```json
  {"host": "https://<your-workspace>", "warehouse_id": "<SQL warehouse id>", "token": "<access token>"}
  ```

  `python3 practice_log.py check` creates `workspace.default.voiceline_takes` and counts its rows.
  `python3 practice_log.py seed` writes eight weeks of sample rows (`sample = true`) so a dashboard has something to show.

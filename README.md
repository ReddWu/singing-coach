# 声线 · 唱歌教练 (Voiceline Singing Coach)

A browser singing coach: import a score, play it back as melody + accompaniment, transpose by octave or semitone, and sing along while the app tracks your pitch and timing live and coaches you afterwards.

## Features
- Import MusicXML / .mxl / MIDI, or **PDF / photos of printed sheet music** (local OMR with [homr](https://github.com/liebharc/homr), lyrics read by Claude and aligned to the melody)
- The part that carries lyrics is picked as the melody to sing; other parts become the accompaniment (auto chords if the score has none)
- Transpose ±octave / ±semitone, tempo 40–160 %, bar-range looping, metronome
- Live pitch detection (YIN) on a scrolling piano roll with numbered-notation (简谱) labels; octave-tolerant scoring
- Per-take score: pitch accuracy, sharp/flat tendency, early/late entries, rushing/dragging, per-bar heat map, coaching tips (read aloud via browser speech)
- Computer-keyboard piano (A–; white keys, W E T Y U O P black keys, Z/X octave)

## Run
```bash
python3 server.py 5173      # then open http://localhost:5173 in Chrome
```
Needs [uv](https://docs.astral.sh/uv/) for PDF/photo import. For lyrics, put a Claude API key in `anthropic_key.txt` (git-ignored) or set `ANTHROPIC_API_KEY`.

"""Read the sung lyrics from sheet-music page images with Claude, measure by measure.

Usage: uv run --with anthropic --with pillow python lyrics.py page1.png [page2.png ...]
Prints JSON: {"staff": <0-based staff index from the top of each system>, "measures": {"<n>": ["syl", ...]}}
Credentials: `ant auth login` profile or ANTHROPIC_API_KEY (the SDK picks either up).
"""
import base64, io, json, sys

import anthropic
from PIL import Image

PROMPT = """These images are the pages, in order, of one piece of sheet music.
Find the staff that carries the sung lyrics (the vocal melody). Number the measures from 1 across all pages in reading order, counting a pickup (incomplete first) measure as measure 1.
For every measure of the vocal staff, list the lyric syllables of the FIRST verse only, in the order they are sung, exactly one entry per sung note that starts a new syllable. Keep the original language and characters (Chinese characters stay one character per syllable). Drop hyphens and melisma underscores. A measure with no lyrics gets an empty list.
Also give staff_index: the 0-based position of that vocal staff counted from the top of each system (0 if the piece has only one staff per system)."""

SCHEMA = {
    "type": "object",
    "properties": {
        "staff_index": {"type": "integer"},
        "measures": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "measure": {"type": "integer"},
                    "syllables": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["measure", "syllables"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["staff_index", "measures"],
    "additionalProperties": False,
}


def encode(path):
    im = Image.open(path)
    im = im.convert("L") if im.mode not in ("L", "RGB") else im
    im.thumbnail((2000, 2000))
    buf = io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return base64.standard_b64encode(buf.getvalue()).decode()


def main(paths):
    content = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": encode(p)}} for p in paths[:8]]
    content.append({"type": "text", "text": PROMPT})
    client = anthropic.Anthropic()
    resp = client.beta.messages.create(
        model="claude-opus-5-5",
        max_tokens=16000,
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{"role": "user", "content": content}],
    )
    if resp.stop_reason == "refusal":
        raise SystemExit("lyrics request was declined")
    data = json.loads(next(b.text for b in resp.content if b.type == "text"))
    out = {"staff": data["staff_index"], "measures": {str(m["measure"]): m["syllables"] for m in data["measures"] if m["syllables"]}}
    print("LYRICS_JSON " + json.dumps(out, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])

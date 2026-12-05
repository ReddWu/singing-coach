"""Attach sung lyrics to homr's MusicXML using OCR (RapidOCR, Chinese + English), and merge pages.

Usage: uv run --with rapidocr_onnxruntime python lyrics_ocr.py OUT.musicxml IMG1 XML1 [IMG2 XML2 ...]

homr writes `<!-- imgpos: x, y -->` inside every note. OCR finds the text lines under each staff;
each lyric syllable is matched to the note above it by horizontal position, keeping reading order.
Prints a JSON summary line: {"lyrics": <syllables attached>, "pages": n}.
"""
import json, re, sys, statistics
import xml.etree.ElementTree as ET

CJK = re.compile(r"[㐀-鿿豈-﫿぀-ヿ가-힯]")
CHORD = re.compile(r"^[A-G][#b♯♭]?(m|maj|min|dim|aug|sus|add|M)?\d*(sus\d|add\d|b\d|#\d)*(/[A-G][#b♯♭]?)?$")
IMGPOS = re.compile(r"imgpos:\s*(-?\d+)\s*,\s*(-?\d+)")


def load(path):
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    return ET.parse(path, parser=parser)


def collect_notes(root):
    """Melody candidates: non-chord, non-rest notes with an image position, grouped into rows (part, staff, system)."""
    notes = []
    for pi, part in enumerate(root.findall("part")):
        system = 0
        for mi, meas in enumerate(part.findall("measure")):
            pr = meas.find("print")
            if mi and pr is not None and (pr.get("new-system") == "yes" or pr.get("new-page") == "yes"):
                system += 1
            for n in meas.findall("note"):
                if n.find("rest") is not None or n.find("chord") is not None or n.find("grace") is not None:
                    continue
                pos = None
                for c in n:
                    if c.tag is ET.Comment:
                        m = IMGPOS.search(c.text or "")
                        if m:
                            pos = (int(m.group(1)), int(m.group(2)))
                if pos is None:
                    continue
                staff = (n.findtext("staff") or "1").strip()
                tie_stop = any(t.get("type") == "stop" for t in n.findall("tie"))
                notes.append({"el": n, "row": (pi, staff, system), "x": pos[0], "y": pos[1], "tie": tie_stop})
    return notes


def tokens_of(line):
    """Split one OCR line into syllable tokens with x centres (CJK: one per character; Latin: split on spaces and hyphens)."""
    box, text = line[0], line[1]
    x0, x1 = min(p[0] for p in box), max(p[0] for p in box)
    chars = list(line[4]) if len(line) > 4 and line[4] else []
    boxes = list(line[3]) if len(line) > 3 and line[3] else []
    if chars and len(chars) == len(boxes) and all(len(c) == 1 for c in chars):
        text = "".join(chars)
        cx = [(min(p[0] for p in bb) + max(p[0] for p in bb)) / 2 for bb in boxes]
    else:  # fall back to spreading the characters evenly over the line box
        cx = [x0 + (x1 - x0) * (i + 0.5) / max(1, len(text)) for i in range(len(text))]
    toks, cur = [], []

    def flush():
        if cur:
            word = "".join(text[i] for i in cur)
            core = word.strip(".,;:!?\"'()“”‘’")
            if core and not CHORD.match(core) and not core.isdigit():
                toks.append({"t": core, "x": sum(cx[i] for i in cur) / len(cur)})
            cur.clear()

    for i, ch in enumerate(text):
        if CJK.search(ch):
            flush()
            toks.append({"t": ch, "x": cx[i]})
        elif ch.isspace() or ch in "-–—_~":
            flush()
        else:
            cur.append(i)
    flush()
    return toks


def align(toks, row_notes, cw):
    """Monotonic DP: match tokens to notes by x, allowing skipped notes (melismas) and stray tokens."""
    n, m = len(toks), len(row_notes)
    INF = float("inf")
    skip_note, skip_tok = 0.9, 1.6
    D = [[INF] * (m + 1) for _ in range(n + 1)]
    B = [[None] * (m + 1) for _ in range(n + 1)]
    D[0][0] = 0
    for i in range(n + 1):
        for j in range(m + 1):
            d = D[i][j]
            if d == INF:
                continue
            if i < n and j < m:
                c = d + min(3.0, abs(toks[i]["x"] - row_notes[j]["x"]) / cw) + (0.6 if row_notes[j]["tie"] else 0)
                if c < D[i + 1][j + 1]:
                    D[i + 1][j + 1], B[i + 1][j + 1] = c, (i, j, "m")
            if j < m and d + skip_note < D[i][j + 1]:
                D[i][j + 1], B[i][j + 1] = d + skip_note, (i, j, "n")
            if i < n and d + skip_tok < D[i + 1][j]:
                D[i + 1][j], B[i + 1][j] = d + skip_tok, (i, j, "t")
    i, j, pairs = n, m, []
    while (i, j) != (0, 0):
        pi, pj, k = B[i][j]
        if k == "m":
            pairs.append((toks[pi], row_notes[pj]))
        i, j = pi, pj
    return pairs


def attach(img, xml_path, engine):
    tree = load(xml_path)
    root = tree.getroot()
    notes = collect_notes(root)
    if not notes or engine is None:
        return tree, 0
    res, _ = engine(img, return_word_box=True)
    if not res:
        return tree, 0
    rows = {}
    for nt in notes:
        rows.setdefault(nt["row"], []).append(nt)
    rinfo = sorted(((statistics.median(v["y"] for v in vs), k) for k, vs in rows.items()))
    ys = [y for y, _ in rinfo]
    gaps = [b - a for a, b in zip(ys, ys[1:]) if b - a > 20]
    gap = statistics.median(gaps) if gaps else 400
    # Assign each OCR line to the staff row just above it; keep only the top lyric line (first verse) per row.
    per_row = {}
    for line in res:
        box = line[0]
        cy = sum(p[1] for p in box) / 4
        h = max(p[1] for p in box) - min(p[1] for p in box)
        above = [(cy - y, k) for y, k in rinfo if cy - y > 0]
        below = [(y - cy, k) for y, k in rinfo if y - cy > 0]
        if not above:
            continue
        dy, key = min(above)
        if dy > 0.8 * gap or (below and min(below)[0] < dy * 0.6):
            continue
        toks = tokens_of(line)
        if toks:
            per_row.setdefault(key, []).append((cy, h, toks))
    count = 0
    for key, lines in per_row.items():
        top = min(c for c, _, _ in lines)
        hmax = max(h for _, h, _ in lines)
        toks = sorted([t for c, _, ts in lines if c - top < 0.7 * hmax for t in ts], key=lambda t: t["x"])
        row_notes = sorted(rows[key], key=lambda v: v["x"])
        xs = [v["x"] for v in row_notes]
        cw = max(12.0, statistics.median([b - a for a, b in zip(xs, xs[1:])] or [40]) * 0.6)
        lo, hi = toks[0]["x"] - 2 * cw, toks[-1]["x"] + 2 * cw
        cand = [v for v in row_notes if lo <= v["x"] <= hi]
        for tok, nt in align(toks, cand, cw):
            el = nt["el"]
            for old in el.findall("lyric"):
                el.remove(old)
            ly = ET.SubElement(el, "lyric", {"number": "1"})
            ET.SubElement(ly, "syllabic").text = "single"
            ET.SubElement(ly, "text").text = tok["t"].rstrip("-")
            count += 1
    return tree, count


def merge(trees):
    base = trees[0].getroot()
    parts = base.findall("part")
    for t in trees[1:]:
        for i, p in enumerate(t.getroot().findall("part")):
            if not parts:
                break
            dst = parts[min(i, len(parts) - 1)]
            for meas in p.findall("measure"):
                dst.append(meas)
    for p in parts:
        for k, meas in enumerate(p.findall("measure")):
            meas.set("number", str(k + 1))
    return trees[0]


def main(argv):
    out, pairs = argv[0], list(zip(argv[1::2], argv[2::2]))
    try:
        from rapidocr_onnxruntime import RapidOCR
        engine = RapidOCR()
    except Exception as e:  # noqa
        print("OCR unavailable:", e, flush=True)
        engine = None
    trees, total = [], 0
    for img, xp in pairs:
        try:
            tree, c = attach(img, xp, engine)
        except Exception as e:  # noqa
            print("OCR failed on", img, ":", e, flush=True)
            tree, c = load(xp), 0
        trees.append(tree)
        total += c
    merged = merge(trees)
    with open(out, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(merged.getroot(), encoding="unicode"))
    print("SUMMARY " + json.dumps({"lyrics": total, "pages": len(pairs)}), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])

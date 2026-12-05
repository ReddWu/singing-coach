"""Read jianpu (numbered notation) sheets, including guitar-tab sheets that carry a jianpu melody line.

Usage: uv run --with rapidocr_onnxruntime python jianpu.py OUT.musicxml IMG1 [IMG2 ...]

OCR (RapidOCR) only finds where the number rows and lyric lines are, and reads the key (1=E), tempo and title.
The notes themselves are read from the image: every glyph in a number row is a connected component, classified by
its shape and position (digit, sustain dash, duration underline, octave dot, augmentation dot, bar line, bracket,
tie), and each digit is recognised on its own crop. Lyrics under a row are matched to the notes above them by x.
Prints `SUMMARY {"jianpu": bool, "notes": n, "lyrics": n, "pages": n}`; writes MusicXML only when it is jianpu.
"""
import json, os, re, statistics, sys
import numpy as np
import cv2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lyrics_ocr import tokens_of, align  # noqa: E402

DIGITS = "01234567"
ROWCHARS = set(DIGITS + "|()-—–i·.:lI")
FULLW = str.maketrans("０１２３４５６７", "01234567")
MAJOR = [0, 2, 4, 5, 7, 9, 11]
PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
FIFTHS = {0: 0, 7: 1, 2: 2, 9: 3, 4: 4, 11: 5, 6: 6, 5: -1, 10: -2, 3: -3, 8: -4, 1: -5}
SPELL = {  # pitch class -> (step, alter), sharp keys vs flat keys
    True: [("C", 0), ("C", 1), ("D", 0), ("D", 1), ("E", 0), ("F", 0), ("F", 1), ("G", 0), ("G", 1), ("A", 0), ("A", 1), ("B", 0)],
    False: [("C", 0), ("D", -1), ("D", 0), ("E", -1), ("E", 0), ("F", 0), ("G", -1), ("G", 0), ("A", -1), ("A", 0), ("B", -1), ("B", 0)],
}


def read_gray(path):
    img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise RuntimeError("cannot read image " + path)
    return img


def ocr_lines(gray, engine):
    """OCR at 2x for small sheets; returns lines in original pixel coordinates."""
    sc = 2 if max(gray.shape) < 2600 else 1
    big = cv2.resize(gray, None, fx=sc, fy=sc, interpolation=cv2.INTER_CUBIC) if sc != 1 else gray
    res, _ = engine(cv2.cvtColor(big, cv2.COLOR_GRAY2BGR), return_word_box=True)
    out = []
    for l in res or []:
        l = list(l)
        l[0] = [[p[0] / sc, p[1] / sc] for p in l[0]]
        if len(l) > 3 and l[3]:
            l[3] = [[[p[0] / sc, p[1] / sc] for p in bb] for bb in l[3]]
        ys = [p[1] for p in l[0]]
        xs = [p[0] for p in l[0]]
        out.append({"raw": l, "text": l[1].translate(FULLW), "y0": min(ys), "y1": max(ys), "x0": min(xs), "x1": max(xs)})
    return out


def find_rows(lines):
    """Number rows: OCR lines made of jianpu characters, clustered by height on the page."""
    cands = []
    for l in lines:
        t = re.sub(r"\s", "", l["text"])
        if not t:
            continue
        nd = sum(c in DIGITS for c in t)
        if nd >= 1 and sum(c in ROWCHARS for c in t) / len(t) >= 0.7:
            cands.append(((l["y0"] + l["y1"]) / 2, l["y1"] - l["y0"], nd))
    cands.sort()
    if not cands:
        return []
    tol = max(8.0, 0.6 * statistics.median(c[1] for c in cands))
    rows = []
    for c in cands:
        if rows and abs(rows[-1][-1][0] - c[0]) < tol:
            rows[-1].append(c)
        else:
            rows.append([c])
    return [(statistics.median(c[0] for c in r), statistics.median(c[1] for c in r)) for r in rows if sum(c[2] for c in r) >= 5]


def read_digit(gray, c, engine):
    x, y, w, h = c["x"], c["y"], c["w"], c["h"]
    if w < 0.45 * h:
        return 1  # the only narrow digit
    p = max(3, h // 5)
    crop = gray[max(0, y - p):y + h + p, max(0, x - p - 3):x + w + p + 3]
    crop = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    r, _ = engine(cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR), use_det=False, use_cls=False)
    t = (r[0][0] if r else "").translate(FULLW)
    for ch in t:
        if ch in DIGITS:
            return int(ch)
    for ch in t:
        if ch in "OoQ":
            return 0
        if ch in "sS":
            return 5
        if ch in "zZ":
            return 2
        if ch in "il|I":
            return 1
    return None


def read_row(gray, bw, yc, hb, engine):
    """All glyphs of one number row, left to right, as tokens."""
    H, W = gray.shape
    # digit height from the components that straddle the row's centre line
    y0, y1 = max(0, int(yc - 2.2 * hb)), min(H, int(yc + 2.2 * hb))
    n, _, st, _ = cv2.connectedComponentsWithStats(bw[y0:y1], connectivity=8)
    hs = [st[i, 3] for i in range(1, n)
          if st[i, 1] + y0 <= yc <= st[i, 1] + y0 + st[i, 3] and 0.2 <= st[i, 2] / max(1, st[i, 3]) <= 0.85 and 0.35 * hb <= st[i, 3] <= 1.6 * hb]
    if len(hs) < 4:
        return None
    dh = statistics.median(hs)
    mids = [st[i, 1] + y0 + st[i, 3] / 2 for i in range(1, n)
            if st[i, 1] + y0 <= yc <= st[i, 1] + y0 + st[i, 3] and abs(st[i, 3] - dh) <= 0.15 * dh]
    if mids:
        yc = statistics.median(mids)
    y0, y1 = max(0, int(yc - 1.95 * dh)), min(H, int(yc + 1.55 * dh))
    n, lab, st, _ = cv2.connectedComponentsWithStats(bw[y0:y1], connectivity=8)
    comps = [{"x": int(st[i, 0]), "y": int(st[i, 1]) + y0, "w": int(st[i, 2]), "h": int(st[i, 3]), "a": int(st[i, 4]), "i": i} for i in range(1, n)]
    digits, dashes, unders, dots, arcs, toks = [], [], [], [], [], []
    for c in comps:
        cx, cy = c["x"] + c["w"] / 2, c["y"] + c["h"] / 2
        c["cx"], c["cy"] = cx, cy
        rel = (cy - yc) / dh
        w, h = c["w"] / dh, c["h"] / dh
        if c["y"] <= y0 and h > 0.5 or c["y"] + c["h"] >= y1 and h > 0.25:
            continue  # cut by the band edge: belongs to the tab above or the lyrics below
        if abs(rel) < 0.3 and 0.7 <= h <= 1.12 and 0.12 <= w <= 0.95:
            digits.append(c)
        elif abs(rel) < 0.35 and h > 1.12 and w <= 0.18:
            toks.append({"k": "bar", "x": cx})
        elif abs(rel) < 0.35 and 1.12 < h <= 1.7 and 0.18 < w <= 0.65:
            # bracket: '(' bulges left, ')' bulges right
            sub = (lab[c["y"] - y0 + c["h"] // 3:c["y"] - y0 + 2 * c["h"] // 3, c["x"]:c["x"] + c["w"]] == c["i"])
            xs = np.nonzero(sub)[1]
            left = xs.size and xs.mean() < c["w"] / 2 - 0.5
            toks.append({"k": "(" if left else ")", "x": cx})
        elif h <= 0.25 and w >= 0.5 and abs(rel) < 0.3:
            dashes.append(c)
        elif h <= 0.22 and w >= 0.6 and 0.45 < rel < 1.35:
            unders.append(c)
        elif 0.1 <= w <= 0.42 and 0.1 <= h <= 0.42 and 0.5 <= c["w"] / c["h"] <= 2 and c["a"] >= 0.5 * c["w"] * c["h"]:
            dots.append(c)
        elif w >= 1.1 and h <= 0.7 and rel < -0.7:
            arcs.append(c)
    if len(digits) < 4:
        return None
    used = set()
    notes = []
    for d in digits:
        deg = read_digit(gray, d, engine)
        if deg is None:
            continue
        up = down = 0
        for k, q in enumerate(dots):
            if abs(q["cx"] - d["cx"]) <= 0.45 * dh:
                if d["y"] - 1.2 * dh < q["cy"] < d["y"]:
                    up += 1; used.add(k)
                elif d["y"] + d["h"] < q["cy"] < d["y"] + d["h"] + 1.2 * dh:
                    down += 1; used.add(k)
        ul = sum(1 for u in unders if u["x"] - 2 <= d["cx"] <= u["x"] + u["w"] + 2)
        t = {"k": "n", "x": d["cx"], "deg": deg, "oct": up - down, "ul": ul, "dot": False, "c": d}
        notes.append(t); toks.append(t)
    for k, q in enumerate(dots):  # augmentation dot: just right of a digit, at its lower half
        if k in used:
            continue
        for t in notes:
            d = t["c"]
            if d["x"] + d["w"] < q["cx"] < d["x"] + d["w"] + 0.9 * dh and d["y"] + 0.3 * d["h"] < q["cy"] < d["y"] + d["h"] + 0.15 * dh:
                t["dot"] = True
                break
    for a in arcs:  # a tie joins two equal notes under the ends of the arc
        ends = []
        for ex in (a["x"], a["x"] + a["w"]):
            near = [t for t in notes if abs(t["x"] - ex) <= 0.7 * dh]
            ends.append(min(near, key=lambda t: abs(t["x"] - ex)) if near else None)
        if ends[0] and ends[1] and ends[0] is not ends[1] and ends[0]["deg"] and (ends[0]["deg"], ends[0]["oct"]) == (ends[1]["deg"], ends[1]["oct"]):
            ends[0]["tie_start"] = True; ends[1]["tie_stop"] = True
        elif ends[0] and not ends[1] and a["x"] + a["w"] > gray.shape[1] * 0.93:
            ends[0]["tie_open"] = True  # runs off the row: may continue on the next row
        elif ends[1] and not ends[0] and a["x"] < notes[0]["x"]:
            ends[1]["tie_close"] = True
    for d in dashes:
        toks.append({"k": "dash", "x": d["cx"]})
    toks.sort(key=lambda t: t["x"])
    notes.sort(key=lambda t: t["x"])
    return {"yc": yc, "dh": dh, "toks": toks, "notes": notes}


def header(lines, page_h):
    info = {}
    top = [l for l in lines if l["y0"] < page_h * 0.22]
    for l in lines:
        m = re.search(r"1\s*=\s*([#b♯♭]?)\s*([A-G])\s*([#b♯♭]?)", l["text"])
        if m and "key" not in info:
            acc = m.group(1) or m.group(3)
            info["key"] = (PC[m.group(2)] + (1 if acc in ("#", "♯") else -1 if acc in ("b", "♭") else 0)) % 12
            info["flat"] = acc in ("b", "♭") or m.group(2) == "F"
    for l in top:
        t = l["text"].strip()
        m = re.search(r"=\s*(\d{2,3})\b", t) or re.fullmatch(r"(\d{2,3})", t)
        if m and 40 <= int(m.group(1)) <= 240 and "tempo" not in info:
            info["tempo"] = int(m.group(1))
        m = re.search(r"(?<!\d)([2346])\s*/\s*([48])(?!\d)", t)
        if m and "ts" not in info and "Capo" not in t:
            info["ts"] = int(m.group(1)) * 4 / int(m.group(2))
    titles = [l for l in top if not re.search(r"[:：=\d]|www|QQ", l["text"]) and len(l["text"].strip()) >= 2]
    if titles:
        info["title"] = max(titles, key=lambda l: l["y1"] - l["y0"])["text"].strip()
    return info


def read_page(path, engine):
    gray = read_gray(path)
    bw = (gray < 150).astype(np.uint8)
    lines = ocr_lines(gray, engine)
    rows = []
    for yc, hb in find_rows(lines):
        r = read_row(gray, bw, yc, hb, engine)
        if r:
            rows.append(r)
    for r in rows:  # the first lyric line under each row
        cand = []
        for l in lines:
            cy = (l["y0"] + l["y1"]) / 2
            if r["yc"] + 1.3 * r["dh"] < cy < r["yc"] + 4.5 * r["dh"]:
                tk = tokens_of(l["raw"])
                if tk:
                    cand.append((cy, tk))
        r["lyr"] = []
        if cand:
            top = min(c[0] for c in cand)
            for cy, tk in cand:
                if cy - top < 0.8 * r["dh"]:
                    r["lyr"] += tk
            r["lyr"].sort(key=lambda t: t["x"])
    return {"rows": rows, "info": header(lines, gray.shape[0]), "has_key": any(re.search(r"1\s*=\s*[#b♯♭]?\s*[A-G]", l["text"]) for l in lines)}


def build(pages):
    """Rows of tokens -> measures of events (beats), with lyrics, ties and instrumental passages marked."""
    measures, cur, last, paren = [], [], None, False
    nlyr = 0
    open_tie = None
    for pg in pages:
        for r in pg["rows"]:
            sung = [t for t in r["notes"] if t["deg"]]
            for t in sung:
                t["tie"] = bool(t.get("tie_stop") or t.get("tie_close"))
            if r["lyr"] and sung:
                for tok, nt in align(r["lyr"], sung, 1.4 * r["dh"]):
                    nt["ly"] = tok["t"]; nlyr += 1
            for t in r["toks"]:
                k = t["k"]
                if k == "(":
                    paren = True
                elif k == ")":
                    paren = False
                elif k == "bar":
                    if cur:
                        measures.append(cur); cur = []
                elif k == "dash":
                    if last is not None:
                        last["d"] += 1.0
                        if last not in cur:  # a sustain carried over the bar line
                            ev = {"deg": last["deg"], "oct": last["oct"], "d": 1.0, "ly": "", "inst": last["inst"], "cont": True}
                            last["d"] -= 1.0
                            cur.append(ev); last = ev
                elif k == "n":
                    ev = {"deg": t["deg"], "oct": t["oct"], "d": (0.5 ** t["ul"]) * (1.5 if t["dot"] else 1.0), "ly": t.get("ly", ""), "inst": paren, "cont": False}
                    if (t.get("tie_stop") or (t.get("tie_close") and open_tie)) and not ev["ly"]:
                        ev["cont"] = True
                    open_tie = None
                    if t.get("tie_open"):
                        open_tie = ev
                    cur.append(ev); last = ev
            if cur:
                measures.append(cur); cur = []
    return measures, nlyr


def to_musicxml(measures, info, out):
    sums = [round(sum(e["d"] for e in m) * 2) / 2 for m in measures]
    ts = info.get("ts")
    if not ts:
        common = statistics.mode(sums) if sums else 4
        ts = common if common in (2, 3, 4, 6) else 4
    # a measure with no words and three or more notes is an instrumental passage
    for m in measures:
        if not any(e["ly"] for e in m) and sum(1 for e in m if e["deg"] and not e["cont"]) >= 3:
            for e in m:
                e["inst"] = True
    key = info.get("key", 0)
    flat = info.get("flat", False)
    base = 60 + key if key <= 8 else 48 + key
    has_inst = any(e["inst"] and e["deg"] for m in measures for e in m)
    DIV = 4

    def note_xml(e, voice_part):
        d16 = max(1, round(e["d"] * DIV))
        mine = bool(e["deg"]) and (e["inst"] == (voice_part == 2))
        if not mine:
            return f"<note><rest/><duration>{d16}</duration><voice>1</voice></note>", d16
        midi = base + MAJOR[e["deg"] - 1] + 12 * e["oct"]
        step, alter = SPELL[not flat][midi % 12]
        x = f"<note><pitch><step>{step}</step>" + (f"<alter>{alter}</alter>" if alter else "") + f"<octave>{midi // 12 - 1}</octave></pitch><duration>{d16}</duration>"
        if e.get("tie_stop"):
            x += '<tie type="stop"/>'
        if e.get("tie_start"):
            x += '<tie type="start"/>'
        x += "<voice>1</voice>"
        if e["ly"]:
            ly = e["ly"].replace("&", "&amp;").replace("<", "&lt;")
            x += f"<lyric><syllabic>single</syllabic><text>{ly}</text></lyric>"
        return x + "</note>", d16

    # held notes (a tie, or a dash carried over a bar line) become MusicXML ties so they sound as one note
    flatl = [e for m in measures for e in m]
    for a, b in zip(flatl, flatl[1:]):
        if b["cont"] and a["deg"] and a["deg"] == b["deg"] and a["oct"] == b["oct"] and a["inst"] == b["inst"]:
            a["tie_start"] = True; b["tie_stop"] = True

    def part(pid):
        xs = []
        for i, m in enumerate(measures):
            body, tot = "", 0
            for e in m:
                x, d = note_xml(e, pid)
                body += x; tot += d
            want = int(ts * DIV)
            if tot < want and i > 0:  # a short measure (a glyph was missed): pad so later bars stay in place
                body += f"<note><rest/><duration>{want - tot}</duration><voice>1</voice></note>"
            attr = ""
            if i == 0:
                attr = (f"<attributes><divisions>{DIV}</divisions><key><fifths>{FIFTHS.get(key, 0)}</fifths></key>"
                        f"<time><beats>{int(ts)}</beats><beat-type>4</beat-type></time></attributes>"
                        f'<direction><sound tempo="{info.get("tempo", 90)}"/></direction>')
            xs.append(f'<measure number="{i + 1}">{attr}{body}</measure>')
        return f'<part id="P{pid}">' + "".join(xs) + "</part>"

    title = (info.get("title") or "Imported score").replace("&", "&amp;").replace("<", "&lt;")
    plist = '<score-part id="P1"><part-name>Voice</part-name></score-part>' + ('<score-part id="P2"><part-name>Instrument</part-name></score-part>' if has_inst else "")
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<score-partwise version="3.1">'
           f"<work><work-title>{title}</work-title></work><part-list>{plist}</part-list>" + part(1) + (part(2) if has_inst else "") + "</score-partwise>\n")
    with open(out, "w", encoding="utf-8") as f:
        f.write(xml)
    return ts


def main():
    out, imgs = sys.argv[1], sys.argv[2:]
    from rapidocr_onnxruntime import RapidOCR
    engine = RapidOCR()
    pages = [read_page(p, engine) for p in imgs]
    nrows = sum(len(p["rows"]) for p in pages)
    ndig = sum(len(r["notes"]) for p in pages for r in p["rows"])
    nbars = sum(1 for p in pages for r in p["rows"] for t in r["toks"] if t["k"] == "bar")
    has_key = any(p["has_key"] for p in pages)
    is_jp = ndig >= 12 and ((has_key and nrows >= 1) or (nrows >= 2 and nbars >= 2))
    summary = {"jianpu": bool(is_jp), "notes": ndig, "lyrics": 0, "pages": len(imgs)}
    if is_jp:
        info = {}
        for p in reversed(pages):
            info.update(p["info"])
        measures, nlyr = build(pages)
        to_musicxml(measures, info, out)
        summary.update(lyrics=nlyr, measures=len(measures), key=info.get("key"), tempo=info.get("tempo"), title=info.get("title"))
        if os.environ.get("JIANPU_DEBUG"):
            for i, m in enumerate(measures):
                print(i + 1, " ".join(("(" if e["inst"] else "") + str(e["deg"]) + ("'" * e["oct"] if e["oct"] > 0 else "," * -e["oct"]) + ":" + str(e["d"]) + (e["ly"] or "") + ("~" if e["cont"] else "") for e in m))
    print("SUMMARY " + json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()

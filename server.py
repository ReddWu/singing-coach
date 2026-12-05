#!/usr/bin/env python3
"""Voiceline local server: serves the app and turns PDF / photos of sheet music into MusicXML with homr.

Usage:  python3 server.py [port]     (default 5173, binds 127.0.0.1)
Needs:  uv (https://docs.astral.sh/uv/). homr reads the notes, RapidOCR reads the lyrics (Chinese and English), PyMuPDF renders PDFs. All run locally, no API key.
"""
import http.server, json, os, re, shutil, subprocess, sys, tempfile, threading, time, uuid, glob, urllib.parse

ROOT = os.path.dirname(os.path.abspath(__file__))
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("PORT") or 5173)
# Hosted mode (VOICELINE_PUBLIC=1): listens on every interface, answers only the API, and lets the hosted page call it.
PUBLIC = os.environ.get("VOICELINE_PUBLIC") == "1"
ORIGINS = [o.strip().rstrip("/") for o in os.environ.get("VOICELINE_ORIGINS", "https://reddwu.github.io").split(",") if o.strip()]
MAX_BYTES = (25 if PUBLIC else 60) * 1024 * 1024
MAX_RUNNING = 2 if PUBLIC else 4
PRIVATE_FILES = re.compile(r"(^|/)(\.|databricks\.json$|[^/]*_(key|token)\.txt$|[^/]*\.(py|log|toml)$|Dockerfile$)", re.I)
UVX = shutil.which("uvx") or os.path.expanduser("~/.local/bin/uvx")
UV = shutil.which("uv") or os.path.expanduser("~/.local/bin/uv")
HOMR = os.environ.get("HOMR_CMD", f"{UVX} --python 3.12 --from homr[cpu] homr --no-title").split()
JOBS = {}
import practice_log  # noqa: E402  (Databricks practice log; inactive until databricks.json exists)
RENDER = r'''
import sys, pymupdf as fitz
doc = fitz.open(sys.argv[1])
for i, page in enumerate(doc):
    if i >= 8: break
    page.get_pixmap(dpi=300).save(f"{sys.argv[2]}/page{i+1:02d}.png")
print(len(doc))
'''


def log(job, line):
    line = line.rstrip()
    if line:
        job["log"].append(line[-300:])
        job["log"] = job["log"][-40:]


def run(cmd, job, cwd, keep=None, env=None):
    p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, env=env)
    for line in p.stdout:
        if keep is not None and line.startswith("SUMMARY "):
            keep.append(line[8:])
            continue
        log(job, line)
    return p.wait()


def work(job, path, workdir):
    try:
        images = [path]
        if path.lower().endswith(".pdf"):
            job["stage"] = "Turning the PDF into images"
            pages = os.path.join(workdir, "pages"); os.makedirs(pages)
            rc = run([UV, "run", "--quiet", "--python", "3.12", "--with", "pymupdf", "python", "-c", RENDER, path, pages], job, workdir)
            images = sorted(glob.glob(os.path.join(pages, "*.png")))
            if rc != 0 or not images:
                raise RuntimeError("could not render the PDF")
        # Jianpu (numbered notation, often printed under guitar tab) has no staff for homr to read: try it first.
        job["stage"] = "Looking at the notation"
        jp_out = os.path.join(workdir, "jianpu.musicxml")
        summary = []
        rc = run([UV, "run", "--quiet", "--python", "3.12", "--with", "rapidocr_onnxruntime", "python", os.path.join(ROOT, "jianpu.py"), jp_out] + images, job, workdir, keep=summary)
        info = json.loads(summary[-1]) if rc == 0 and summary else {}
        if info.get("jianpu") and os.path.exists(jp_out):
            with open(jp_out, encoding="utf-8") as f:
                job["xml"] = f.read()
            job["kind"] = "jianpu"; job["lyricsCount"] = info.get("lyrics", 0)
            job["state"] = "done"; job["stage"] = "Done"
            return
        xmls = []
        for i, img in enumerate(images):
            job["stage"] = f"Reading notes, page {i+1} of {len(images)} (the first run downloads models and can take a few minutes)"
            before = set(glob.glob(os.path.join(workdir, "**", "*.musicxml"), recursive=True))
            rc = run(HOMR + [img], job, workdir)
            new = sorted(set(glob.glob(os.path.join(workdir, "**", "*.musicxml"), recursive=True)) - before, key=os.path.getmtime)
            if rc == 0 and new:
                xmls.append((img, new[-1]))
        if not xmls:
            raise RuntimeError("note recognition failed: " + (job["log"][-1] if job["log"] else "homr produced nothing"))
        job["stage"] = "Reading the lyrics (OCR)"
        out = os.path.join(workdir, "result.musicxml")
        summary = []
        args = [a for pair in xmls for a in pair]
        rc = run([UV, "run", "--quiet", "--python", "3.12", "--with", "rapidocr_onnxruntime", "python", os.path.join(ROOT, "lyrics_ocr.py"), out] + args, job, workdir, keep=summary)
        src = out if rc == 0 and os.path.exists(out) else xmls[0][1]
        if src != out:
            job["lyricsError"] = "lyrics step failed, imported page 1 notes only"
        with open(src, encoding="utf-8") as f:
            job["xml"] = f.read()
        if summary:
            job["lyricsCount"] = json.loads(summary[-1]).get("lyrics", 0)
        job["state"] = "done"; job["stage"] = "Done"
    except Exception as e:  # noqa
        job["state"] = "error"; job["error"] = str(e)
    finally:
        job["t1"] = time.time()
        shutil.rmtree(workdir, ignore_errors=True)


class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=ROOT, **k)

    def send_json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b))); self.send_header("Cache-Control", "no-store"); self.cors(); self.end_headers(); self.wfile.write(b)

    def cors(self):
        origin = (self.headers.get("Origin") or "").rstrip("/")
        if origin and (origin in ORIGINS or re.match(r"^http://(localhost|127\.0\.0\.1)(:\d+)?$", origin)):
            self.send_header("Access-Control-Allow-Origin", origin); self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Filename")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS"); self.send_header("Access-Control-Max-Age", "86400")

    def do_OPTIONS(self):
        self.send_response(204); self.cors(); self.send_header("Content-Length", "0"); self.end_headers()

    def do_POST(self):
        if self.path == "/api/takes":  # one finished take -> the Databricks practice log
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > 64 * 1024:
                    return self.send_json({"ok": False, "error": "bad request"}, 400)
                take = json.loads(self.rfile.read(n).decode("utf-8"))
                cfg = practice_log.config()
                if not cfg:
                    return self.send_json({"ok": False, "error": "Databricks is not set up"}, 503)
                practice_log.add_take(cfg, take)
                return self.send_json({"ok": True, "table": practice_log.table(cfg)})
            except Exception as e:  # noqa
                return self.send_json({"ok": False, "error": str(e)[:300]}, 502)
        if self.path != "/api/omr":
            return self.send_json({"error": "not found"}, 404)
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > MAX_BYTES:
            return self.send_json({"error": f"file is empty or larger than {MAX_BYTES >> 20} MB"}, 400)
        now = time.time()
        for k in [k for k, j in JOBS.items() if j.get("t1") and now - j["t1"] > 1800]:
            JOBS.pop(k, None)
        if sum(1 for j in JOBS.values() if j["state"] == "running") >= MAX_RUNNING:
            return self.send_json({"error": "the server is busy reading other scores, try again in a minute"}, 429)
        name = urllib.parse.unquote(self.headers.get("X-Filename") or "score.png")
        ext = os.path.splitext(name)[1].lower()
        if ext not in (".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"):
            return self.send_json({"error": "only PDF or image files"}, 400)
        workdir = tempfile.mkdtemp(prefix="omr-")
        path = os.path.join(workdir, "score" + ext)
        with open(path, "wb") as f:
            left = n
            while left > 0:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk: break
                f.write(chunk); left -= len(chunk)
        jid = uuid.uuid4().hex[:12]
        JOBS[jid] = job = {"state": "running", "stage": "Queued", "log": [], "t0": time.time(), "name": name}
        threading.Thread(target=work, args=(job, path, workdir), daemon=True).start()
        self.send_json({"id": jid})

    def do_GET(self):
        if self.path.startswith("/api/omr/"):
            job = JOBS.get(self.path.rsplit("/", 1)[-1])
            if not job:
                return self.send_json({"error": "unknown job"}, 404)
            out = {k: job.get(k) for k in ("state", "stage", "error", "name")}
            out["elapsed"] = round((job.get("t1") or time.time()) - job["t0"])
            out["last"] = job["log"][-1] if job["log"] else ""
            if job["state"] == "done":
                out["xml"] = job["xml"]
                out["lyricsError"] = job.get("lyricsError")
                out["lyricsCount"] = job.get("lyricsCount", 0)
                out["kind"] = job.get("kind", "staff")
            return self.send_json(out)
        if self.path.startswith("/api/takes"):
            try:
                cfg = practice_log.config()
                if not cfg:
                    return self.send_json({"ok": False, "error": "Databricks is not set up"}, 503)
                user = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("user", ["anon"])[0]
                return self.send_json({"ok": True, "table": practice_log.table(cfg), "takes": practice_log.takes(cfg, user)})
            except Exception as e:  # noqa
                return self.send_json({"ok": False, "error": str(e)[:300]}, 502)
        if self.path == "/api/health":
            try:
                dbx = bool(practice_log.config())
            except Exception:  # noqa
                dbx = False
            return self.send_json({"ok": True, "uvx": bool(shutil.which("uvx") or os.path.exists(UVX)), "databricks": dbx})
        path = urllib.parse.unquote(urllib.parse.urlparse(self.path).path)
        if PUBLIC or PRIVATE_FILES.search(path):  # hosted mode serves no files; locally, never hand out code, keys or dotfiles
            return self.send_json({"error": "not found"}, 404)
        return super().do_GET()

    def log_message(self, fmt, *a):
        if "/api/omr/" not in str(a[0] if a else ""):
            super().log_message(fmt, *a)


if __name__ == "__main__":
    srv = http.server.ThreadingHTTPServer((os.environ.get("VOICELINE_HOST") or ("0.0.0.0" if PUBLIC else "127.0.0.1"), PORT), H)
    print(f"Voiceline running at http://localhost:{PORT}/  (homr: {' '.join(HOMR)})", flush=True)
    srv.serve_forever()

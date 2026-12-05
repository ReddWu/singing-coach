#!/usr/bin/env python3
"""声线 local server: serves the app and turns PDF / photos of sheet music into MusicXML with homr.

Usage:  python3 server.py [port]     (default 5173, binds 127.0.0.1)
Needs:  uv (https://docs.astral.sh/uv/) for homr; PDFs are rendered to images with PyMuPDF via uv.
"""
import http.server, json, os, shutil, subprocess, sys, tempfile, threading, time, uuid, glob, urllib.parse

ROOT = os.path.dirname(os.path.abspath(__file__))
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5173
UVX = shutil.which("uvx") or os.path.expanduser("~/.local/bin/uvx")
UV = shutil.which("uv") or os.path.expanduser("~/.local/bin/uv")
HOMR = os.environ.get("HOMR_CMD", f"{UVX} --python 3.12 --from homr[cpu] homr --no-title").split()
JOBS = {}
KEYFILE = os.path.join(ROOT, "anthropic_key.txt")


def claude_env():
    env = dict(os.environ)
    if not env.get("ANTHROPIC_API_KEY") and os.path.exists(KEYFILE):
        env["ANTHROPIC_API_KEY"] = open(KEYFILE).read().strip()
    return env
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
        if keep is not None and line.startswith("LYRICS_JSON "):
            keep.append(line[12:])
            continue
        log(job, line)
    return p.wait()


def work(job, path, workdir):
    try:
        images = [path]
        if path.lower().endswith(".pdf"):
            job["stage"] = "正在把 PDF 转成图片"
            pages = os.path.join(workdir, "pages"); os.makedirs(pages)
            rc = run([UV, "run", "--quiet", "--python", "3.12", "--with", "pymupdf", "python", "-c", RENDER, path, pages], job, workdir)
            images = sorted(glob.glob(os.path.join(pages, "*.png")))
            if rc != 0 or not images:
                raise RuntimeError("PDF 转图片失败")
        job["stage"] = f"正在识谱（{len(images)} 页，第一次运行要下载模型，可能需要几分钟）"
        rc = run(HOMR + images, job, workdir)
        outs = sorted(glob.glob(os.path.join(workdir, "**", "*.musicxml"), recursive=True), key=os.path.getmtime)
        if rc != 0 or not outs:
            raise RuntimeError("识谱失败：" + (job["log"][-1] if job["log"] else "homr 没有输出"))
        with open(outs[-1], encoding="utf-8") as f:
            job["xml"] = f.read()
        if os.environ.get("SKIP_LYRICS") != "1":
            job["stage"] = "正在用 Claude 识别歌词"
            got = []
            rc = run([UV, "run", "--quiet", "--python", "3.12", "--with", "anthropic", "--with", "pillow", "python", os.path.join(ROOT, "lyrics.py")] + images, job, workdir, keep=got, env=claude_env())
            if got:
                try:
                    job["lyrics"] = json.loads(got[-1])
                except ValueError:
                    job["lyricsError"] = "歌词结果解析失败"
            else:
                last = job["log"][-1] if job["log"] else "未知原因"
                job["lyricsError"] = "还没有配置 Claude API key" if "authentication" in last.lower() else "歌词识别失败：" + last
        job["state"] = "done"; job["stage"] = "完成"
    except Exception as e:  # noqa
        job["state"] = "error"; job["error"] = str(e)
    finally:
        job["t1"] = time.time()


class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=ROOT, **k)

    def send_json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b))); self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(b)

    def do_POST(self):
        if self.path != "/api/omr":
            return self.send_json({"error": "not found"}, 404)
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > 60 * 1024 * 1024:
            return self.send_json({"error": "文件为空或太大（上限 60MB）"}, 400)
        name = urllib.parse.unquote(self.headers.get("X-Filename") or "score.png")
        ext = os.path.splitext(name)[1].lower()
        if ext not in (".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"):
            return self.send_json({"error": "只支持 PDF 或图片"}, 400)
        workdir = tempfile.mkdtemp(prefix="omr-")
        path = os.path.join(workdir, "score" + ext)
        with open(path, "wb") as f:
            left = n
            while left > 0:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk: break
                f.write(chunk); left -= len(chunk)
        jid = uuid.uuid4().hex[:12]
        JOBS[jid] = job = {"state": "running", "stage": "排队中", "log": [], "t0": time.time(), "name": name}
        threading.Thread(target=work, args=(job, path, workdir), daemon=True).start()
        self.send_json({"id": jid})

    def do_GET(self):
        if self.path.startswith("/api/omr/"):
            job = JOBS.get(self.path.rsplit("/", 1)[-1])
            if not job:
                return self.send_json({"error": "任务不存在"}, 404)
            out = {k: job.get(k) for k in ("state", "stage", "error", "name")}
            out["elapsed"] = round((job.get("t1") or time.time()) - job["t0"])
            out["last"] = job["log"][-1] if job["log"] else ""
            if job["state"] == "done":
                out["xml"] = job["xml"]
                out["lyrics"] = job.get("lyrics")
                out["lyricsError"] = job.get("lyricsError")
            return self.send_json(out)
        if self.path == "/api/health":
            return self.send_json({"ok": True, "uvx": bool(shutil.which("uvx") or os.path.exists(UVX))})
        return super().do_GET()

    def log_message(self, fmt, *a):
        if "/api/omr/" not in str(a[0] if a else ""):
            super().log_message(fmt, *a)


if __name__ == "__main__":
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H)
    print(f"声线 running at http://localhost:{PORT}/  (homr: {' '.join(HOMR)})", flush=True)
    srv.serve_forever()

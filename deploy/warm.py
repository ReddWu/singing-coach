"""Build-time warm-up: run the whole recognition pipeline once so every model is inside the image."""
import os, sys, tempfile, shutil
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server

for kind in ("png",):
    d = tempfile.mkdtemp(prefix="warm-")
    src = os.path.join(d, "score." + kind)
    shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), "warm.png"), src)
    job = {"state": "running", "stage": "", "log": [], "t0": 0}
    server.work(job, src, d)
    print(job["state"], job.get("error"), job.get("lyricsCount"), *job["log"][-5:], sep="\n")
    assert job["state"] == "done", job.get("error")
# PDF rendering too
import subprocess
d = tempfile.mkdtemp(prefix="warm-")
subprocess.check_call([server.UV, "run", "--quiet", "--python", "3.12", "--with", "pymupdf", "python", "-c", "import pymupdf; print(pymupdf.__doc__)"], cwd=d)

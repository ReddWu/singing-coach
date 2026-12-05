"""Practice log in Databricks: every take's pitch and rhythm scores, so progress can be charted over weeks.

Credentials stay on this machine: `databricks.json` next to this file (git-ignored)
    {"host": "https://<workspace>", "warehouse_id": "<SQL warehouse id>", "token": "<access token>"}
or the DATABRICKS_HOST / DATABRICKS_WAREHOUSE_ID / DATABRICKS_TOKEN environment variables.
Optional keys: "catalog" (default workspace), "schema" (default default), "table" (default voiceline_takes).

Uses the SQL Statement Execution API (POST /api/2.0/sql/statements) with named parameters. Standard library only.

    python3 practice_log.py check     create the table if needed and count the rows
    python3 practice_log.py seed      replace the sample rows (sample = true) with eight weeks of sample practice
"""
import datetime, json, os, random, re, sys, time, urllib.error, urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
_ready = False


def config():
    cfg = {}
    path = os.path.join(ROOT, "databricks.json")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:  # noqa
            cfg = {}
    for k, env in (("host", "DATABRICKS_HOST"), ("warehouse_id", "DATABRICKS_WAREHOUSE_ID"), ("token", "DATABRICKS_TOKEN")):
        if not cfg.get(k) and os.environ.get(env):
            cfg[k] = os.environ[env]
    if not all(cfg.get(k) for k in ("host", "warehouse_id", "token")):
        return None
    host = str(cfg["host"]).strip().rstrip("/")
    if not host.startswith("http"):
        host = "https://" + host
    cfg["host"] = host
    for k, d in (("catalog", "workspace"), ("schema", "default"), ("table", "voiceline_takes")):
        v = str(cfg.get(k) or d)
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", v):
            raise ValueError(f"databricks.json: {k} must be a plain identifier")
        cfg[k] = v
    return cfg


def table(cfg):
    return f"{cfg['catalog']}.{cfg['schema']}.{cfg['table']}"


def _call(cfg, method, path, body=None):
    req = urllib.request.Request(cfg["host"] + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + str(cfg["token"]).strip(), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode()).get("message", "")
        except Exception:  # noqa
            msg = ""
        raise RuntimeError(f"Databricks answered {e.code}" + (": " + msg[:200] if msg else "")) from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"cannot reach Databricks ({e.reason})") from None


def sql(cfg, statement, params=None):
    """Run one statement; returns rows as dicts. Waits for a cold warehouse to start."""
    body = {"warehouse_id": cfg["warehouse_id"], "statement": statement, "wait_timeout": "30s", "on_wait_timeout": "CONTINUE"}
    if params:
        body["parameters"] = [{"name": k, "type": t, **({"value": str(v)} if v is not None else {})} for k, (v, t) in params.items()]
    r = _call(cfg, "POST", "/api/2.0/sql/statements", body)
    t0 = time.time()
    while r.get("status", {}).get("state") in ("PENDING", "RUNNING") and time.time() - t0 < 120:
        time.sleep(1.5)
        r = _call(cfg, "GET", "/api/2.0/sql/statements/" + r["statement_id"])
    state = r.get("status", {}).get("state")
    if state != "SUCCEEDED":
        raise RuntimeError("Databricks statement " + str(state or "failed") + ": " + str(r.get("status", {}).get("error", {}).get("message", ""))[:200])
    cols = [c["name"] for c in r.get("manifest", {}).get("schema", {}).get("columns", [])]
    return [dict(zip(cols, row)) for row in (r.get("result", {}).get("data_array") or [])]


def ensure(cfg):
    global _ready
    if not _ready:
        sql(cfg, f"CREATE TABLE IF NOT EXISTS {table(cfg)} (ts TIMESTAMP, user_id STRING, song STRING, score INT, pitch INT, rhythm INT, "
                 "cents DOUBLE, off_ms DOUBLE, semis INT, tempo DOUBLE, bars STRING, sample BOOLEAN)")
        _ready = True


def _num(v, lo, hi, kind=float):
    try:
        x = kind(float(v))
    except (TypeError, ValueError):
        return None
    return x if lo <= x <= hi else None


def add_take(cfg, t):
    ensure(cfg)
    ts = str(t.get("ts") or datetime.datetime.now(datetime.timezone.utc).isoformat())[:40]
    sql(cfg, f"INSERT INTO {table(cfg)} VALUES (to_timestamp(:ts), :user_id, :song, :score, :pitch, :rhythm, :cents, :off_ms, :semis, :tempo, :bars, false)", {
        "ts": (ts, "STRING"), "user_id": (str(t.get("user") or "anon")[:64], "STRING"), "song": (str(t.get("song") or "")[:200], "STRING"),
        "score": (_num(t.get("score"), 0, 100, int), "INT"), "pitch": (_num(t.get("pitch"), 0, 100, int), "INT"), "rhythm": (_num(t.get("rhythm"), 0, 100, int), "INT"),
        "cents": (_num(t.get("cents"), -1200, 1200), "DOUBLE"), "off_ms": (_num(t.get("off_ms"), -5000, 5000), "DOUBLE"),
        "semis": (_num(t.get("semis"), -24, 24, int), "INT"), "tempo": (_num(t.get("tempo"), 0.1, 4), "DOUBLE"),
        "bars": (json.dumps(t.get("bars") or [])[:4000], "STRING")})


def takes(cfg, user):
    ensure(cfg)
    rows = sql(cfg, f"SELECT date_format(ts, \"yyyy-MM-dd'T'HH:mm:ss'Z'\") AS ts, song, score, pitch, rhythm, sample FROM {table(cfg)} "
                    "WHERE user_id = :u OR sample ORDER BY ts LIMIT 5000", {"u": (str(user)[:64], "STRING")})
    out = []
    for r in rows:
        out.append({"ts": r["ts"], "song": r["song"], "score": _num(r["score"], 0, 100, int), "pitch": _num(r["pitch"], 0, 100, int),
                    "rhythm": _num(r["rhythm"], 0, 100, int), "sample": str(r["sample"]).lower() == "true"})
    return out


def sample_takes(weeks=8, now=None):
    """Eight weeks of made-up practice, always the same: scores climb, with the wobble real practice has."""
    rnd = random.Random(20261205)
    now = now or datetime.datetime.now(datetime.timezone.utc)
    songs = ["Ode to Joy (Beethoven)", "Two Tigers 两只老虎 (folk tune)", "Twinkle, Twinkle (folk tune)"]
    out = []
    for w in range(weeks):
        f = w / (weeks - 1)
        for k in range(rnd.choice((3, 4, 4, 5))):
            day = now - datetime.timedelta(days=(weeks - 1 - w) * 7 + rnd.randint(0, 6), minutes=rnd.randint(0, 600))
            pitch = max(20, min(99, round(56 + 31 * f ** 0.8 + rnd.gauss(0, 5))))
            rhythm = max(20, min(99, round(52 + 30 * f ** 1.2 + rnd.gauss(0, 6))))
            out.append({"ts": day.strftime("%Y-%m-%dT%H:%M:%SZ"), "song": rnd.choice(songs), "score": round(.75 * pitch + .25 * rhythm), "pitch": pitch, "rhythm": rhythm, "sample": True})
    out.sort(key=lambda t: t["ts"])
    return out


def seed(cfg):
    ensure(cfg)
    sql(cfg, f"DELETE FROM {table(cfg)} WHERE sample")
    rows = sample_takes()
    vals, params = [], {}
    for i, t in enumerate(rows):
        vals.append(f"(to_timestamp(:ts{i}), 'sample', :song{i}, :sc{i}, :p{i}, :r{i}, NULL, NULL, 0, 1.0, '[]', true)")
        params.update({f"ts{i}": (t["ts"], "STRING"), f"song{i}": (t["song"], "STRING"), f"sc{i}": (t["score"], "INT"), f"p{i}": (t["pitch"], "INT"), f"r{i}": (t["rhythm"], "INT")})
    sql(cfg, f"INSERT INTO {table(cfg)} VALUES " + ", ".join(vals), params)
    return len(rows)


if __name__ == "__main__":
    cfg = config()
    if not cfg:
        sys.exit("No Databricks settings: create databricks.json next to this file (see the top of practice_log.py).")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd == "seed":
        print(f"Wrote {seed(cfg)} sample rows (sample = true) to {table(cfg)}")
    else:
        ensure(cfg)
        print(table(cfg), "rows:", sql(cfg, f"SELECT count(*) AS n, count_if(sample) AS sample_rows FROM {table(cfg)}"))

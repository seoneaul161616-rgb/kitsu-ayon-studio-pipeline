"""Studio Kitsu patch: date pickers for Start / Due + faster writes (Zou 1.0.51 + its web UI).

Runs INSIDE the kitsu container (see run_ui_speed.sh):
    /opt/zou/env/bin/python kitsu_ui_speed_patch.py apply|revert|status

web  - Asset/Shot metadata columns whose field name is "start" or "due" (the Studio schedule columns) get a real
       date input (type the date or pick it from the calendar) in the Create / Edit asset dialog (MetadataField)
       and in the list cells (MetadataInput). Value format stays YYYY-MM-DD, which kitsu_status_sync reads.
db   - Every Kitsu write (assign, status, dates) commits several times; on the NAS each commit waits for the disk.
       status measures commit time with synchronous_commit on/off and Redis publish time; apply turns
       synchronous_commit off for the whole server when that is the bottleneck (crash-safe: a power cut can lose
       at most the last ~0.6 s of writes, it never corrupts the database). revert resets it.
No container restart needed (static files + pg_reload_conf).
"""
import glob
import os
import re
import shutil
import sys
import time

MARK = "/*studio-date*/"
WEB_ROOTS = ["/opt/zou/kitsu", "/opt/kitsu", "/opt/kitsu/dist", "/usr/share/nginx/html", "/var/www", "/opt"]
DATE_EXPR = "[`start`,`due`].includes({v}.descriptor.field_name)?`date`:"

# (file pattern, regex, replacement builder)
WEB_EDITS = [
    ("MetadataField-*.js",
     re.compile(r"type:(\w)\.descriptor\.data_type,(?=\"model-value\")"),
     lambda m: "type:" + DATE_EXPR.format(v=m.group(1)) + m.group(1) + ".descriptor.data_type" + MARK + ","),
    ("TableMetadataHeaderMenu-*.js",
     re.compile(r"\{key:0,class:`input-editor`,(readonly:!\w+\.value,onInput:\w+\[0\]\|\|\(\w+\[0\]=e=>\w+\((\w)\.entity)"),
     lambda m: "{key:0,class:`input-editor`,type:" + DATE_EXPR.format(v=m.group(2)) + "`text`" + MARK + "," + m.group(1)),
]


def web_files(pattern):
    found = []
    for root in WEB_ROOTS:
        found += glob.glob(os.path.join(root, "**", "assets", pattern), recursive=True)
    return sorted(set(f for f in found if not f.endswith(".studio_ui_orig")))


def web(mode):
    out = []
    for pattern, rx, build in WEB_EDITS:
        files = web_files(pattern)
        if not files:
            out.append(f"FAIL {pattern}: not found")
        for path in files:
            name = os.path.basename(path)
            text = open(path, encoding="utf-8").read()
            orig = path + ".studio_ui_orig"
            if mode == "revert":
                if os.path.exists(orig):
                    shutil.copy2(orig, path); os.remove(orig); out.append(f"reverted {name}")
                else:
                    out.append(f"stock {name}")
                continue
            if MARK in text:
                out.append(f"patched {name}"); continue
            hits = list(rx.finditer(text))
            if len(hits) != 1:
                out.append(f"FAIL {name}: anchor found {len(hits)}x - Kitsu changed, not patched"); continue
            if mode != "apply":
                out.append(f"stock {name}"); continue
            if not os.path.exists(orig):
                shutil.copy2(path, orig)
            h = hits[0]
            text = text[:h.start()] + build(h) + text[h.end():]
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            # stale precompressed copies would be served instead of the patched file
            for ext in (".gz", ".br"):
                if os.path.exists(path + ext):
                    shutil.move(path + ext, path + ext + ".studio_ui_orig")
            out.append(f"patched {name}")
    return out


LEGEND_MARK = "<!--studio-status-legend-->"
LEGEND_RX = re.compile(re.escape(LEGEND_MARK) + r".*?" + re.escape(LEGEND_MARK) + r"\n?", re.S)


def legend(mode):
    """Status legend under the search bar (status_legend.js, copied next to this script) -> index.html."""
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "status_legend.js")
    pages = [p for root in WEB_ROOTS for p in glob.glob(os.path.join(root, "**", "index.html"), recursive=True)
             if os.path.isdir(os.path.join(os.path.dirname(p), "assets")) and "Kitsu" in open(p, encoding="utf-8").read()]
    if not pages:
        return ["FAIL index.html: Kitsu index not found"]
    out = []
    for path in sorted(set(pages)):
        text = open(path, encoding="utf-8").read()
        stripped = LEGEND_RX.sub("", text)
        if mode == "revert":
            if stripped != text:
                open(path, "w", encoding="utf-8").write(stripped)
                out.append(f"reverted legend {path}")
            else:
                out.append(f"stock legend {path}")
            continue
        if mode != "apply":
            out.append(("patched" if stripped != text else "stock") + f" legend {path}")
            continue
        if not os.path.exists(src):
            out.append("FAIL legend: status_legend.js missing next to the patch script"); continue
        if "</body>" not in stripped:
            out.append(f"FAIL legend: no </body> in {path}"); continue
        if not os.path.exists(path + ".studio_ui_orig"):
            shutil.copy2(path, path + ".studio_ui_orig")
        js = open(src, encoding="utf-8").read()
        block = f"{LEGEND_MARK}<script>{js}</script>{LEGEND_MARK}\n"
        open(path, "w", encoding="utf-8").write(stripped.replace("</body>", block + "</body>", 1))
        out.append(f"patched legend {path} (re-applied with current js)")
    return out


def db_connect():
    kw = dict(host=os.environ.get("DB_HOST", "localhost"), port=os.environ.get("DB_PORT", "5432"),
              user=os.environ.get("DB_USERNAME", "postgres"),
              password=os.environ.get("DB_PASSWORD", "mysecretpassword"),
              dbname=os.environ.get("DB_DATABASE", "zoudb"))
    try:
        import psycopg2 as pg
    except ImportError:
        import psycopg as pg  # Zou 1.0.x ships psycopg 3
    conn = pg.connect(**kw)
    conn.autocommit = True
    return conn


def commit_ms(conn, sync, n=25):
    """Median time of one INSERT + COMMIT (each its own transaction)."""
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute(f"SET synchronous_commit TO {sync}")
    conn.autocommit = False
    xs = []
    for i in range(n):
        t0 = time.perf_counter()
        cur.execute("INSERT INTO studio_bench VALUES (%s)", (i,))
        conn.commit()
        xs.append((time.perf_counter() - t0) * 1000)
    conn.autocommit = True
    xs.sort()
    return xs[len(xs) // 2]


def redis_ms(n=25):
    try:
        import redis
        r = redis.Redis(host=os.environ.get("KV_HOST", "localhost"), port=int(os.environ.get("KV_PORT", "6379")))
        xs = []
        for _ in range(n):
            t0 = time.perf_counter(); r.publish("studio-bench", "x"); xs.append((time.perf_counter() - t0) * 1000)
        xs.sort()
        return f"{xs[len(xs) // 2]:.1f} ms"
    except Exception as e:  # noqa: BLE001
        return f"n/a ({e.__class__.__name__})"


def superuser_sql(sql):
    """The Zou DB user is not a superuser; the bundled Postgres runs in this container, so use the local postgres
    account (peer auth over the socket), then reload so running Zou sessions pick the value up."""
    import subprocess
    for cmd in (["su", "postgres", "-s", "/bin/sh", "-c", f'psql -v ON_ERROR_STOP=1 -Atc "{sql}" -c "SELECT pg_reload_conf()"'],
                ["runuser", "-u", "postgres", "--", "psql", "-v", "ON_ERROR_STOP=1", "-Atc", sql, "-c", "SELECT pg_reload_conf()"]):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        except FileNotFoundError:
            continue
        if r.returncode == 0:
            return f"superuser ok: {sql}"
        last = (r.stderr or r.stdout).strip()[:200]
    raise RuntimeError(f"superuser psql failed: {last if 'last' in dir() else 'no su/runuser'}")


def db(mode):
    out = []
    conn = db_connect(); cur = conn.cursor()
    cur.execute("SHOW synchronous_commit"); before = cur.fetchone()[0]
    cur.execute("CREATE TABLE IF NOT EXISTS studio_bench (x int)")
    on, off = commit_ms(conn, "on"), commit_ms(conn, "off")
    cur = conn.cursor()
    cur.execute("DROP TABLE studio_bench")
    out.append(f"server synchronous_commit={before} | commit median: on {on:.1f} ms, off {off:.1f} ms | "
               f"redis publish {redis_ms()}")
    print(out[-1], flush=True)
    if mode == "apply":
        if on > 15 and on > 3 * off:
            out.append(superuser_sql("ALTER SYSTEM SET synchronous_commit TO off"))
            out.append("applied synchronous_commit=off (disk commit was the bottleneck)")
        else:
            out.append("skipped synchronous_commit: commits are not the bottleneck")
    elif mode == "revert":
        out.append(superuser_sql("ALTER SYSTEM RESET synchronous_commit"))
        out.append("reset synchronous_commit to default")
    time.sleep(1)
    cur.execute("SHOW synchronous_commit"); out.append(f"now synchronous_commit={cur.fetchone()[0]}")
    conn.close()
    return out


def main():
    mode = next((a for a in sys.argv[1:] if a in ("apply", "revert", "status")), "status")
    lines = web(mode)
    lines += legend(mode)
    try:
        lines += db(mode)
    except Exception as e:  # noqa: BLE001
        lines.append(f"FAIL db: {e.__class__.__name__}: {e}")
    print("\n".join(lines))
    print("RESULT:", "ERRORS" if any(x.startswith("FAIL") for x in lines) else "OK")


if __name__ == "__main__":
    main()

"""Transfer only scan text and structured notes over the existing Mac mini SSH alias."""
import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from memory import ROOT, DB, digest

REMOTE = 'exec /usr/bin/python3 -B "$HOME/Library/Application Support/xiong-operation/daily-memory-release/tools/daily_memory/sync.py" receive'


def receive():
    record = json.load(sys.stdin)
    key = digest(json.dumps(record, sort_keys=True).encode())
    if not isinstance(record["chats"], list):
        raise ValueError()
    with sqlite3.connect(ROOT / "inbox.db") as db:
        db.execute("CREATE TABLE IF NOT EXISTS scans(id TEXT PRIMARY KEY, stamp TEXT, record TEXT)")
        db.execute(
            "INSERT OR IGNORE INTO scans VALUES(?,?,?)",
            (key, record["stamp"], json.dumps(record, ensure_ascii=False)),
        )
    print(key, flush=True)
    # Ingest new WeChat summary candidates and privately send a numbered review list.
    summary = record.get("summary") or {}
    if summary:
        try:
            import brief
            import store

            added = store.ingest_summary(key, record["stamp"], summary, root=ROOT)
            if added:
                brief.push_review(dt.date.today(), root=ROOT)
        except Exception as exc:
            print(f"review notify skipped: {exc}", file=sys.stderr)


def upload():
    with sqlite3.connect(DB) as db:
        db.execute("CREATE TABLE IF NOT EXISTS sent(id TEXT PRIMARY KEY)")
        for key, day, raw in db.execute("SELECT id,day,raw FROM scans ORDER BY day DESC"):
            memo = ROOT / (key + ".json")
            scan = json.loads(raw)
            item = dict(
                stamp=scan.get("window", {}).get("end") or day,
                chats=db.execute("SELECT title,body FROM chats WHERE scan=? ORDER BY chat", (key,)).fetchall(),
                summary=json.loads(memo.read_text()) if memo.exists() else {},
            )
            data = json.dumps(item, sort_keys=True).encode()
            code = digest(data)
            if db.execute("SELECT 1 FROM sent WHERE id=?", (code,)).fetchone():
                continue
            res = subprocess.run(
                ["/usr/bin/ssh", "-oBatchMode=yes", "-oConnectTimeout=4", "macmini-remote", REMOTE],
                input=data,
                capture_output=True,
                timeout=12,
            )
            if res.returncode or res.stdout.strip() != code.encode():
                raise RuntimeError("sync pending")
            db.execute("INSERT OR IGNORE INTO sent VALUES(?)", (code,))
            db.commit()


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1] == "receive":
        receive()
    else:
        if sys.argv[1] == "note":
            path = Path(sys.argv[2])
            note = json.loads(path.read_bytes())
            dest = ROOT / (digest((path.parent / "scan_results.json").read_bytes()) + ".json")
            payload = {k: note.get(k, []) for k in ("todos", "replies")}
            if note.get("reviewed_on_mac"):
                payload["reviewed_on_mac"] = True
                payload["decisions"] = note.get("decisions") or []
            dest.write_text(json.dumps(payload, ensure_ascii=False))
        upload()

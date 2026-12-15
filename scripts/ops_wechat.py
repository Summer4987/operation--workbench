"""Use the existing verified owner-only bridge. Never write to the bridge database."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path
from urllib import error, request

from ops_digest import locked

CONTROL = Path.home() / "qiwei-enterprise/Robot-Enterprise-v1.3.0/working/wechat-knowledge-bridge/control"
URL = "http://127.0.0.1:18878/operator/notify"


def database():
    return closing(sqlite3.connect((CONTROL/"control.sqlite3").as_uri()+"?mode=ro", uri=True, timeout=1))


def owner():
    cfg = json.loads((CONTROL/"config.json").read_text())
    status = json.loads((CONTROL/"status.json").read_text())
    pair = json.loads((CONTROL/"owner-external.json").read_text())
    binding = cfg["binding_id"]
    if not (binding and cfg.get("channel") == "zqx" and cfg.get("send_enabled")
            and status["binding_id"] == pair["binding"] == binding
            and status.get("account") == "active" and status.get("online") is True
            and status.get("running") and status.get("send_enabled")
            and 0 <= time.time()-status["updated_at"] < 60
            and re.fullmatch(r"OwnerWX-[0-9a-f]{12}", pair["target"])):
        raise ValueError("微信通道未就绪")
    with database() as db:
        def get(key):
            row = db.execute("select value from kv where key=?", (key,)).fetchone()
            return json.loads(row[0]) if row else None
        verified = get("owner_external_verified:"+binding) or {}
        if (get("active_binding") != binding or verified.get("target") != pair["target"]
                or verified.get("room") not in (2,4) or (get("mute_until") or 0)>time.time()):
            raise ValueError("未确认微信绑定或通道暂停")
    return binding, pair["target"]


def submit(folder, text, token_file):
    """False means definitely not queued. A timeout may have reached the phone."""
    with locked(folder):
        try:
            binding, target = owner()
            token = token_file.read_text().strip()
            if not token:
                return False
            req = request.Request(URL, data=json.dumps({"text":text}).encode(),
                headers={"Content-Type":"application/json","Authorization":"Bearer "+token})
            relay = request.build_opener(request.ProxyHandler({}))
            pending = folder / (uuid.uuid4().hex + ".pending")
            item = dict(binding=binding, target=target, text=text, at=time.time())
            pending.write_text(json.dumps(item, ensure_ascii=False))
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
            return False
        try:
            with relay.open(req, timeout=3) as response:
                response.read()
        except error.HTTPError as exc:
            if exc.code in (403,503):
                pending.unlink()
                return False
        except error.URLError as exc:
            if isinstance(exc.reason, ConnectionRefusedError):
                pending.unlink()
                return False
        except Exception:
            pass
        return True


def receipt(db, item):
    # The relay splits replies at 1000 characters. An observed message takes
    # precedence over a conflicting device failure. Never resend a partial reply.
    text = item["text"]
    parts = [text[i:i+1000] for i in range(0,len(text),1000)]
    rows = db.execute("""select o.job_id,o.body,o.state,e.device_state from outbox o
        left join enterprise_sends e on e.binding=o.binding_id and e.outbox_id=o.id
        where o.binding_id=? and o.target=? and o.created between ? and ?
          and o.job_id like 'watch-%' order by o.rowid""",
        (item["binding"],item["target"],item["at"],item["at"]+30)).fetchall()
    jobs = {}
    for job, body, state, device in rows:
        jobs.setdefault(job,[]).append((body,state,device))
    matches = [v for v in jobs.values() if [r[0] for r in v]==parts]
    if len(matches)!=1:
        return "unknown"
    rows = matches[0]
    if all(s=="observed_in_chat" for _,s,_ in rows):
        return "observed_in_chat"
    if all(s=="observed_in_chat" or d=="succeeded" for _,s,d in rows):
        return "succeeded"
    if all(s!="observed_in_chat" and d=="failed" for _,s,d in rows):
        return "failed"
    if all(s in ("cancelled_group_rule","stale_not_sent") for _,s,d in rows):
        return "failed"
    return "unknown"


def reconcile(folder, record, fallback):
    for path in folder.glob("*.pending"):
        with locked(folder):
            if not path.exists():
                continue
            item = json.loads(path.read_text())
            with database() as db:
                state = receipt(db,item)
            age = time.time()-item["at"]
            if state=="unknown" and age < 86400:
                continue
            # Claim before any network operation, even if a later receipt is ambiguous.
            claimed = path.with_suffix(".claimed")
            path.rename(claimed)
        ok = state in ("succeeded","observed_in_chat")
        record(item["text"],"wechat",ok,state)
        if state=="failed" and age < 1800:
            fallback(item["text"])
        claimed.unlink()

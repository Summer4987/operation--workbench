"""Update only the current WeCom display name and exact group mention alias."""
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

OLD, NEW = "熊小小助手", "熊小小BOT"


def migrate(root):
    path = root / "config.json"
    original = path.read_bytes()
    config = json.loads(original)
    if config.get("bot_account_label") not in (OLD, NEW):
        raise ValueError("非预期的企微名称")
    config["bot_account_label"] = NEW
    with sqlite3.connect((root / "control.sqlite3").as_uri() + "?mode=rw", uri=True) as db:
        db.execute("BEGIN IMMEDIATE")
        for target, data in db.execute("SELECT target,data FROM group_policies").fetchall():
            policy = json.loads(data)
            if policy.get("alias") != OLD:
                continue
            if policy.get("binding") not in (None, config["binding_id"]):
                raise ValueError("群绑定不符")
            policy["alias"] = NEW
            db.execute("UPDATE group_policies SET data=? WHERE target=?",
                       (json.dumps(policy, ensure_ascii=False), target))
        key = "binding_profile:" + config["binding_id"]
        row = db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        if row and json.loads(row[0]).get("name") == OLD:
            profile = dict(json.loads(row[0]), name=NEW)
            db.execute("UPDATE kv SET value=? WHERE key=?", (json.dumps(profile, ensure_ascii=False), key))
        if path.read_bytes() != original:
            raise RuntimeError("配置已变化")
        if json.loads(original)["bot_account_label"] == OLD:
            with tempfile.NamedTemporaryFile(dir=root, mode="w", delete=False, encoding="utf-8") as tmp:
                json.dump(config, tmp, ensure_ascii=False, indent=2)
            os.replace(tmp.name, path)


if __name__ == "__main__":
    migrate(Path(sys.argv[1]).resolve())

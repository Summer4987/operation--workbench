import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts.qwai_bot_name import migrate, OLD, NEW


class RenameTest(unittest.TestCase):
    def test_preserve_binding_and_custom_alias(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "config.json"
            path.write_text(json.dumps(dict(binding_id="a", bot_account_label=OLD, owner="fixed")))
            with sqlite3.connect(root / "control.sqlite3") as db:
                db.executescript("CREATE TABLE group_policies(target,data); CREATE TABLE kv(key,value);")
                for alias in [OLD, "custom"]:
                    db.execute("INSERT INTO group_policies VALUES (?,?)",
                               (alias, json.dumps(dict(alias=alias, binding="a", state="draft"))))
                db.execute("INSERT INTO kv VALUES ('binding_profile:a',?)", (json.dumps(dict(name=OLD)),))
                db.commit()
                migrate(root)
                migrate(root)
                self.assertEqual(json.loads(path.read_text()), dict(binding_id="a", bot_account_label=NEW, owner="fixed"))
                self.assertEqual([json.loads(r[0]) for r in db.execute("SELECT data FROM group_policies")],
                                 [dict(alias=x, binding="a", state="draft") for x in [NEW, "custom"]])
                self.assertEqual(json.loads(db.execute("SELECT value FROM kv").fetchone()[0])["name"], NEW)

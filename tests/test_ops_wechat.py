import json
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import ops_notify as n
import ops_wechat as w


class Wechat(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root/"ops_digest/receipts"
        self.folder.parent.mkdir()
        (self.folder.parent/"personal-wechat").touch()
        for mod, name, value in [(w,"CONTROL",self.root),(n,"SEND_LOG_DIR",self.root/"ops_notify"),
                                 (n,"ASSISTANT_TOKEN",self.root/"token")]:
            m=patch.object(mod,name,value)
            m.start()
            self.addCleanup(m.stop)
        n.ASSISTANT_TOKEN.write_text("example")
        self.target="OwnerWX-123456abcdef"
        self.save("config",dict(channel="zqx",send_enabled=True,binding_id="b"))
        self.save("owner-external",dict(binding="b",target=self.target))
        self.save("status",dict(binding_id="b",running=True,online=True,send_enabled=True,
                                account="active",updated_at=time.time()))
        self.db=sqlite3.connect(self.root/"control.sqlite3")
        self.addCleanup(self.db.close)
        self.db.executescript("""create table kv(key,value);
            create table outbox(id,job_id,target,binding_id,body,state,created);
            create table enterprise_sends(outbox_id,binding,device_state);""")
        self.db.executemany("insert into kv values(?,?)",[
            ("active_binding",json.dumps("b")),
            ("owner_external_verified:b",json.dumps(dict(target=self.target,room=2)))])
        self.db.commit()
        self.item=dict(binding="b",target=self.target,text="通知",at=time.time())

    def save(self,name,value):
        (self.root/(name+".json")).write_text(json.dumps(value))

    def add(self,device,body="通知",state="submitted",job="watch-test"):
        self.db.execute("insert into outbox values(?,?,?,?,?,?,?)",
                        (body,job,self.target,"b",body,state,time.time()))
        self.db.execute("insert into enterprise_sends values(?,?,?)",(body,"b",device))
        self.db.commit()

    def test_owner(self):
        self.assertEqual(w.owner(),("b",self.target))
        self.save("owner-external",dict(binding="b",target="OwnerWX-123456abcdee"))
        with self.assertRaises(ValueError):
            w.owner()

    def test_offline(self):
        self.save("status",dict(binding_id="b",online=False))
        with patch.object(n,"notify_via_webhook",return_value=(True,"ok")) as group:
            self.assertTrue(n.send_cleaned("通知")[0])
            group.assert_called_once()

    def test_timeout(self):
        with patch.object(w.request,"build_opener") as relay, patch.object(n,"notify_via_webhook") as group:
            relay.return_value.open.side_effect=TimeoutError()
            self.assertTrue(n.send_cleaned("通知")[0])
            self.assertEqual(len(list(self.folder.glob("*.pending"))),1)
            w.reconcile(self.folder,Mock(),group)
            group.assert_not_called()

    def test_receipts(self):
        self.add("succeeded")
        self.assertEqual(w.receipt(self.db,self.item),"succeeded")
        self.db.execute("update outbox set state='observed_in_chat'")
        self.assertEqual(w.receipt(self.db,self.item),"observed_in_chat")
        self.add("failed",job="watch-second")
        self.assertEqual(w.receipt(self.db,self.item),"unknown")

    def test_fallback_once(self):
        self.folder.mkdir()
        (self.folder/"test.pending").write_text(json.dumps(self.item))
        self.add("failed")
        group=Mock()
        for _ in range(2):
            w.reconcile(self.folder,Mock(),group)
        group.assert_called_once_with("通知")

    def test_partial(self):
        self.add("succeeded","甲"*1000)
        self.add("failed","乙")
        self.item["text"]="甲"*1000+"乙"
        self.assertEqual(w.receipt(self.db,self.item),"unknown")

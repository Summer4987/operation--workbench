import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from scripts import longxia_advisor as a


class Advisor(unittest.TestCase):
    def setUp(self):
        self.data = {"0":{"store":"清河","yesterday":{"orders":20},"baseline":{}}}

    def test_failover_and_recovery(self):
        for error in [RuntimeError("额度用尽"),OSError(),subprocess.TimeoutExpired("x",1),
                      "", "{}", '{"0":true}', '{"0":99}', '{"0":"command"}']:
            with patch.object(a,"invoke",side_effect=[error,'{"0":5}','{"0":0}']) as f:
                self.assertEqual(a.advise(self.data,False)[:2],("Antigravity",{"0":5}))
                self.assertEqual(a.advise(self.data,False)[0],"Codex")
                self.assertNotIn("清河",f.call_args.args[1])

    def test_both_down(self):
        with patch.object(a,"invoke",side_effect=OSError()):
            provider,actions,errors = a.advise(self.data,False)
            self.assertIsNone(provider)
            self.assertFalse(actions)
            self.assertEqual(len(errors),2)

    def test_live(self):
        with patch.object(a,"invoke",return_value='{"0":2}'):
            self.assertEqual(a.advise(self.data,True)[1]["0"],10)
            self.data["0"]["today"] = dict(bid=1.1,maxBid=1.1,spend=20,expected=40)
            self.assertEqual(a.advise(self.data,True)[1]["0"],3)

    def test_backup_uses_verified_model(self):
        with patch.object(a,"run",return_value='{"0":0}') as run:
            a.invoke("Antigravity","test")
            args = run.call_args.args[0]
            self.assertEqual(args[args.index("--model")+1],"gemini-4-neon-low")
            self.assertIn("--sandbox",args)
            self.assertEqual(args[args.index("--mode")+1],"plan")

    def test_timeout(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(subprocess.TimeoutExpired):
            a.run([sys.executable,"-c","import time; time.sleep(10)"],tmp,timeout=.1)

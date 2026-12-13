import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from scripts import bid_ai as b, bid_review as review


class BidAI(unittest.TestCase):
    now = datetime(2026,12,13,11,15)

    def point(self, minute, spend=200):
        return dict(type="decision",at=int(self.now.replace(minute=minute).timestamp()*1000),
                    expected=2000,actual=spend,before=60,simulation=False)

    def test_schedule(self):
        self.assertEqual(set(b.OPENINGS),{588,978})
        self.assertEqual(set(b.REVIEWS),{795,1215})
        self.assertEqual(b.CHECKS,[*range(645,750,15),*range(1035,1200,15)])
        with patch.object(b.sys,"argv",["bid_ai","--scheduled"]),patch.object(b,"datetime") as d,patch.object(b.ai,"invoke") as invoke:
            d.now.return_value=self.now.replace(minute=13)
            b.main()
            invoke.assert_not_called()

    def test_only_confirmed_edits_and_real_observations(self):
        p=self.point(10)
        v=dict(type="verified",at=p["at"],before=60,after=80)
        r=review.summarize([p,dict(p,simulation=True),dict(p,opening=True),v,dict(v,opening=True)],self.now,"lunch")
        self.assertEqual(len(r["points"]),1)
        self.assertEqual(r["edits"],[[670,20]])
        self.assertFalse(review.summarize([p],self.now,"dinner")["points"])

    def test_exception_read_only_once(self):
        shops={"el:1":{"name":"清河"}}
        logs=[self.point(4)]
        with tempfile.TemporaryDirectory() as folder,patch.object(b.ai.meal,"load",return_value={"logs":logs}),patch.object(b.ai,"invoke",return_value='{"0":6}') as invoke:
            out=Path(folder)
            def run():
                return review.run(out,self.now,"lunch",shops,True,True)
            run()
            invoke.assert_not_called()
            logs.extend([self.point(7),self.point(10)])
            run()
            run()
            invoke.assert_called_once()
            self.assertNotIn("清河",invoke.call_args.args[1])
            self.assertFalse((out/"current.json").exists())
            self.assertEqual(json.loads(next(out.glob("*exception.json")).read_text())["advice"]["el:1"],"检查统计更新")

    def test_token_accounting_and_readonly_review(self):
        usage=list(b.ai.token_usage('invalid\n{"type":"turn.completed","usage":{"input_tokens":100,"cached_input_tokens":80,"output_tokens":15,"raw":"ignored"}}'))
        self.assertEqual(sum(usage[0][k] for k in ("input_tokens","output_tokens")),115)
        self.assertNotIn("raw",usage[0])
        with tempfile.TemporaryDirectory() as folder,patch.object(b.ai,"usage_sink",usage),patch.object(b.ai,"FLEET",Path(folder)),patch.object(b.ai,"invoke",return_value='{"0":1}'):
            out=Path(folder)
            (out/"state-1.json").write_text(json.dumps({"logs":[self.point(10)]}))
            (out/"2026-12-13-lunch.json").write_text(json.dumps({"usage":usage}))
            review.run(out,self.now,"lunch",{"mt:1":{}},True,False)
            doc=json.loads((out/"2026-12-13-lunch-review.json").read_text())
            self.assertEqual(doc["dailyTokens"]["input_tokens"],200)
            self.assertEqual(doc["tokens"]["cached_input_tokens"],160)

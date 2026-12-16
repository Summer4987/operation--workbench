import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import customer_complaints as ai
from render_customer_messages import complaint_panel


class ComplaintTests(unittest.TestCase):
    def setUp(self):
        messages = [
            dict(role="customer", content="昨天少饭", on_target_date=False),
            dict(role="merchant", content="少汤吗", on_target_date=True),
            dict(role="customer", content="少了牛排，电话13812345678", on_target_date=True),
        ]
        self.data = dict(target_date="2026-12-11", scopes={"甲|美团": dict(
            status="ready", sessions=[dict(messages=messages)])})

    def test_scope_and_cache(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(ai, "classify", return_value={"1": "漏牛排"}) as call:
            self.assertIsNone(ai.analysis(self.data, Path(folder)))
            issues = ai.analysis(self.data, Path(folder), generate=True)
            self.assertEqual(issues, {("甲|美团", 0): "漏牛排"})
            self.assertEqual(issues, ai.analysis(self.data, Path(folder), generate=True))
            call.assert_called_once_with({"1": ["少了牛排，…"]})
            self.data["scopes"]["甲|美团"]["sessions"][0]["messages"][-1]["content"] = "谢谢"
            self.assertIsNone(ai.analysis(self.data, Path(folder)))

    def test_incomplete_or_unsupported(self):
        with patch.object(ai, "resolve_settings", return_value=dict(api_key="test", model="test", base_url="https://api.deepseek.com")), \
                patch.object(ai.urllib.request, "urlopen"), patch.object(ai.json, "load") as load:
            for raw in ('{}', '{"1":{"issue":"漏送","quote":"不存在的原文"}}'):
                load.return_value = {"choices": [{"message": {"content": raw}}]}
                if raw == '{}':
                    with self.assertRaises(ValueError):
                        ai.classify({"1": ["你好"]})
                else:
                    self.assertEqual(ai.classify({"1": ["你好"]}), {"1": None})
            load.return_value = {"choices": [{"message": {"content": '{"1":{"issue":"餐品冷","quote":"凉了，没法吃"},"2":null}'}}]}
            self.assertEqual(ai.classify({"1": ["都凉了", "没法吃了"], "2":["谢谢"]}), {"1":"餐品冷"})

    def test_partial_source_and_link(self):
        html = complaint_panel(self.data, [{"store": "甲"}], {("甲|美团", 0): "漏送<牛排>"})
        self.assertIn("淘宝闪购采集不完整", html)
        self.assertIn("漏送&lt;牛排&gt;", html)
        self.assertIn('data-case="0"', html)

    def test_lookback_links_only_same_session_scope_and_evidence(self):
        import json
        import copy
        scope = self.data['scopes']['甲|美团']
        scope.update(store='甲', platform='美团')
        scope['sessions'][0]['id'] = 'stable'
        with tempfile.TemporaryDirectory() as tmp, patch.object(ai,'classify',return_value={'1':'漏牛排'}) as call:
            folder = Path(tmp)
            (folder/'captures').mkdir()
            (folder/'captures'/'raw.json').write_text(json.dumps(scope))
            ai.analysis(self.data, folder, generate=True)
            updated = copy.deepcopy(self.data)
            sessions = updated['scopes']['甲|美团']['sessions']
            sessions.insert(0,dict(sessions[0], id='other'))
            with patch('customer_message_data.project_scope',side_effect=lambda raw,day:raw):
                self.assertEqual(ai.analysis(updated, folder), {('甲|美团',0):None, ('甲|美团',1):'漏牛排'})
                sessions[1]['messages'][-1]['content']='换了内容'
                self.assertIsNone(ai.analysis(updated,folder)[('甲|美团',1)])
                (folder/'captures'/'raw.json').unlink()
                self.assertIsNone(ai.analysis(updated,folder))
            call.assert_called_once()

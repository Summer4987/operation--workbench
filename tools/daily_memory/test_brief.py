import datetime as dt
from unittest import TestCase
from unittest.mock import patch
import brief
import ops_notify


class Brief(TestCase):
    def test_date(self):
        today=dt.date(2026,12,16)
        self.assertEqual(brief.date_of('明天早上',today),today+brief.DAY)
        with patch.object(brief,'wechat',return_value=[(today,dict(summary=dict(todos=[
                dict(task='见面',deadline='明天'),dict(task='购物',deadline='今天')]),chats=[]))]), \
                patch.object(brief,'hub',return_value=[]),patch.object(brief.memo,'connect',return_value={}), \
                patch.object(brief.memo,'fetch',return_value=[]):
            text=brief.answer('明天有什么待办',today)
            self.assertIn('见面',text)
            self.assertNotIn('购物',text)

    def test_private(self):
        with patch('ops_wechat.submit',return_value=False),patch('ops_notify.group_fallback') as group:
            self.assertFalse(ops_notify.private_todo('今日待办',None))
            group.assert_not_called()

    def test_dedupe(self):
        today=dt.date(2026,12,16)
        def samples(h,scene,*args):
            return [dict(date="2026-12-15",text=t) for t in (
                "明天上午10点提醒我处理门店手机电池。",
                "设置一个提醒事项明天上午10点处理门店的手机电池问题。")] if scene=="transcripts" else []
        with patch.object(brief,'wechat',return_value=[]),patch.object(brief,'hub',return_value=[]), \
                patch.object(brief.memo,'connect',return_value={}),patch.object(brief.memo,'fetch',side_effect=samples):
            text=brief.answer('今天有什么待办',today)
            self.assertEqual(text.count('手机电池'),1)

    def test_single_submission(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp,patch.object(brief,'ROOT',Path(tmp)), \
                patch.object(brief,'answer',return_value="今日事项"),patch('time.sleep'), \
                patch('ops_notify.private_todo',return_value=True) as send,patch('ops_wechat.reconcile'):
            brief.push(dt.datetime(2026,12,16,9,59))
            send.assert_not_called()
            brief.push(dt.datetime(2026,12,16,10,0))
            brief.push(dt.datetime(2026,12,16,10,1))
            send.assert_called_once()

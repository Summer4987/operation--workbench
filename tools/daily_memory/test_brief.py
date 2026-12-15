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

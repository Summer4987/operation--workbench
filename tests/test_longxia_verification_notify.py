import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import longxia_verification_notify as notify

NOW = 1793091600000


def status():
    return {'schema': 1, 'generatedAt': NOW, 'stores': [
        {'id': str(i), 'name': f'门店{i}', 'paused': False, 'message': '正常巡检', 'resultAt': NOW} for i in range(8)]}


def challenge(value, index=0, current=True):
    value['stores'][index].update(paused=True, message='本店当前显示美团安全验证' if current else '本店曾发生安全验证跳转')


class VerificationAlerts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'notify.json'
        self.sent = []

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, text):
        self.sent.append(text)
        return True

    def test_batch_dedup_and_restart(self):
        value = status()
        challenge(value)
        challenge(value, 1, current=False)
        value['stores'][2].update(paused=True, message='本店已人工暂停')
        original = copy.deepcopy(value)
        first = notify.process_status(value, self.path, self.send, NOW)
        self.assertEqual(first['attempted'], 2)
        self.assertEqual(len(self.sent), 1)
        self.assertIn('当前显示验证码', self.sent[0])
        self.assertIn('曾发生验证跳转，需检查当前页面', self.sent[0])
        self.assertIn('恢复本店', self.sent[0])
        self.assertNotIn('门店2', self.sent[0])
        value['generatedAt'] += 15000
        value['stores'][0]['resultAt'] += 15000
        self.assertEqual(notify.process_status(value, self.path, self.send, NOW + 15000)['attempted'], 0)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(original['stores'][0]['paused'], True)

    def test_recovery_rearms_and_new_store_alerts(self):
        value = status();challenge(value)
        notify.process_status(value, self.path, self.send, NOW)
        value['stores'][0]['paused'] = False
        value['generatedAt'] = NOW + 15000
        notify.process_status(value, self.path, self.send, NOW + 15000)
        challenge(value);challenge(value, 3)
        value['generatedAt'] = NOW + 30000
        self.assertEqual(notify.process_status(value, self.path, self.send, NOW + 30000)['attempted'], 2)
        self.assertEqual(len(self.sent), 2)

    def test_failure_retries_without_marking_delivered(self):
        value = status();challenge(value)
        result = notify.process_status(value, self.path, lambda _: False, NOW)
        self.assertFalse(result['delivered'])
        value['generatedAt'] = NOW + 15000
        self.assertEqual(notify.process_status(value, self.path, self.send, NOW + 15000)['attempted'], 0)
        value['generatedAt'] = NOW + 30000
        self.assertTrue(notify.process_status(value, self.path, self.send, NOW + 30000)['delivered'])
        self.assertEqual(json.loads(self.path.read_text())['incidents']['0']['attempts'], 2)

    def test_runtime_fault_stays_deduplicated_through_restart_until_verified_read(self):
        value = status()
        store = value['stores'][0]
        store.update(status='error', message='推广页读取超时', snapshotAt=NOW - 60_000)
        self.assertEqual(notify.process_status(value, self.path, self.send, NOW)['attempted'], 1)
        value['generatedAt'] = NOW + 15_000
        store.update(status='running', message='等待下一轮检查', resultAt=None)
        notify.process_status(value, self.path, self.send, NOW + 15_000)
        store.update(status='error', message='推广页读取超时', resultAt=NOW + 30_000)
        self.assertEqual(notify.process_status(value, self.path, self.send, NOW + 30_000)['attempted'], 0)
        store.update(status='running', message='真实执行检查通过', resultAt=NOW + 45_000, snapshotAt=NOW + 45_000)
        notify.process_status(value, self.path, self.send, NOW + 45_000)
        store.update(status='error', message='推广页读取超时', resultAt=NOW + 60_000)
        self.assertEqual(notify.process_status(value, self.path, self.send, NOW + 60_000)['attempted'], 1)

    def test_stale_invalid_and_nonverification_status_do_not_send_or_clear_state(self):
        value = status();challenge(value)
        notify.process_status(value, self.path, self.send, NOW)
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            notify.process_status(status(), self.path, self.send, NOW + 100000)
        self.assertEqual(self.path.read_bytes(), before)
        invalid = status();invalid['stores'][1]['id'] = '0'
        with self.assertRaises(ValueError):
            notify.process_status(invalid, self.path, self.send, NOW)
        healthy = status();healthy['stores'][0].update(paused=False, message='历史安全验证已恢复')
        healthy['stores'][1].update(paused=True, message='午餐预算达到，推广暂停')
        self.assertEqual(notify.process_status(healthy, self.path, self.send, NOW)['attempted'], 0)
        self.assertEqual(len(self.sent), 1)

    def test_manual_verification_blocker_also_alerts_without_pause_flag(self):
        value = status()
        value['stores'][0].update(status='error', message='页面出现验证或访问限制，请人工接管')
        value['stores'][1].update(status='running', message='历史安全验证已恢复')
        result = notify.process_status(value, self.path, self.send, NOW)
        self.assertEqual(result['attempted'], 1)
        self.assertIn('检测到验证或访问限制，需人工检查', self.sent[0])
        self.assertNotIn('门店1', self.sent[0])

    def test_runtime_timeout_never_requests_login_or_captcha(self):
        value = status()
        value['stores'][0].update(status='error', message='本店读取超过 60 秒（页面脚本：locateTarget / hashframe），已关闭页面并让出队列；登录会话保留')
        result = notify.process_status(value, self.path, self.send, NOW)
        self.assertEqual(result['attempted'], 1)
        self.assertEqual(notify.incident_kind(value['stores'][0]), 'fault')
        text = self.sent[0]
        self.assertIn('门店读取/运行故障', text)
        self.assertIn('等待既有巡检队列复查', text)
        for misleading in ['验证码', '安全验证', '重新登录', '手动完成验证', '恢复本店']:
            self.assertNotIn(misleading, text)

    def test_real_login_and_mixed_batch_keep_per_store_instructions(self):
        value = status()
        value['stores'][0].update(status='login_required', message='需要重新登录')
        value['stores'][1].update(status='error', message='页面脚本未响应')
        challenge(value, 2)
        notify.process_status(value, self.path, self.send, NOW)
        text = self.sent[0]
        self.assertIn('门店掉线或登录失效，请重新登录', text)
        self.assertIn('当前显示验证码', text)
        fault_section = text.split('门店：门店1')[1].split('门店：门店2')[0]
        self.assertIn('巡检队列复查', fault_section)
        self.assertNotIn('恢复本店', fault_section)

    def poll(self, value, seconds):
        value['generatedAt'] = NOW + seconds * 1000
        return notify.process_status(value, self.path, self.send, value['generatedAt'])['attempted']

    def test_transient_submission_old_success_and_repeated_polls_are_silent(self):
        value = status()
        store = value['stores'][0]
        store.update(status='pending', pending=1, message='开场价已设置并回读确认', resultAt=NOW-600000)
        self.poll(value, 0)
        store.update(resultAt=NOW+15000, message='上次提交结果待核对')
        for seconds in [15, 30, 240, 480]:
            self.poll(value, seconds)
        store.update(status='running', pending=0, resultAt=NOW+500000)
        self.poll(value, 500)
        self.assertFalse(self.sent)
        self.assertFalse(json.loads(self.path.read_text())['incidents'])

    def test_two_rounds_batch_recheck_dedup_and_rearm(self):
        value = status()
        a,b,c = value['stores'][:3]
        for store in [a,b,c]:
            store.update(status='pending', pending=1, message='上次提交结果待核对')
        self.poll(value, 0)
        a.update(resultAt=NOW+180000)
        self.poll(value, 180)
        b.update(resultAt=NOW+240000)
        c.update(resultAt=NOW+240000)
        self.poll(value, 240)
        c.update(status='running', pending=0)
        self.poll(value, 345)
        self.assertFalse(self.sent)
        self.assertEqual(self.poll(value, 360), 2)
        self.assertEqual(len(self.sent), 1)
        self.assertIn('门店0、门店1', self.sent[0])
        self.assertNotIn('门店2', self.sent[0])
        self.assertEqual(self.sent[0].count('上次保存结果待核对'), 1)
        self.assertEqual(self.poll(value, 600), 0)
        a.update(status='running', pending=0)
        self.poll(value, 615)
        a.update(status='pending', pending=1, resultAt=NOW+630000)
        self.poll(value, 630)
        a.update(resultAt=NOW+810000)
        self.poll(value, 810)
        self.assertEqual(self.poll(value, 990), 1)

    def test_login_and_verification_bypass_wait_and_resolved_batch_is_cancelled(self):
        value = status()
        a = value['stores'][0]
        a.update(status='pending', pending=1)
        self.poll(value, 0)
        a.update(resultAt=NOW+180000)
        self.poll(value, 180)
        challenge(value, 1)
        value['stores'][2].update(status='login_required')
        self.assertEqual(self.poll(value, 195), 2)
        self.assertNotIn('门店0', self.sent[0])
        a.update(status='running', pending=0)
        self.assertEqual(self.poll(value, 360), 0)
        self.assertNotIn('pendingBatchUntil', json.loads(self.path.read_text()))

    def test_ninth_store_and_sixteen_store_capacity(self):
        for count in (9, 16):
            value = status()
            value['stores'] += [{'id': str(i), 'name': f'门店{i}', 'paused': False, 'message': '正常'} for i in range(8, count)]
            challenge(value, count - 1)
            path = self.path.with_name(f'notify-{count}.json')
            self.assertEqual(notify.process_status(value, path, self.send, NOW)['attempted'], 1)
            self.assertIn(f'门店{count - 1}', self.sent[-1])
        value['stores'].append({'id': '17', 'paused': False})
        with self.assertRaises(ValueError):
            notify.process_status(value, self.path, self.send, NOW)


if __name__ == '__main__':
    unittest.main()


def test_shared_account_hold_is_not_resent_as_one_alert_per_store():
    now = 1794710000000
    status = {'schema': 1, 'generatedAt': now, 'stores': [
        {'id': 'one', 'paused': True, 'message': '同账号安全验证暂停：龙虾与采集任务均等待人工确认后恢复'},
        {'id': 'two', 'paused': True, 'message': '同账号安全验证暂停：龙虾与采集任务均等待人工确认后恢复'},
    ]}
    assert notify.verification_stores(status, now) == {}

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import cleanup_chrome_tabs as cleanup


class BrowserTaskProtectionTests(unittest.TestCase):
    def test_active_budget_or_collector_prevents_tab_reads_and_closes(self):
        for task in ['meituan_budget_cdp.py', 'collect_customer_messages.py', 'collect_review_pages.py', 'realtime_order_income.py']:
            with self.subTest(task=task), patch.object(cleanup, 'active_browser_tasks', return_value=[task]), \
                 patch.object(cleanup, 'read_json') as read:
                result = cleanup.cleanup_port(9222, dry_run=False, max_per_category=1)
                self.assertTrue(result['skipped'])
                self.assertEqual(result['closed'], [])
                read.assert_not_called()

    def test_inspects_script_arguments_without_matching_log_filenames(self):
        commands = '\n'.join([
            '/usr/bin/python3 "store-inspection/meituan_budget_cdp.py" --mode preview',
            '/usr/bin/python3 scripts/collect_customer_messages.py',
            'tail /tmp/collect_review_pages.py.log',
        ])
        with patch.object(cleanup.subprocess, 'run', return_value=SimpleNamespace(stdout=commands)):
            self.assertEqual(cleanup.active_browser_tasks(), ['collect_customer_messages.py', 'meituan_budget_cdp.py'])

    def test_idle_browser_still_cleans_duplicate_tabs(self):
        tabs = [dict(type='page', id=str(n), url='https://e.waimai.meituan.com/', title='store') for n in range(2)]
        with patch.object(cleanup, 'active_browser_tasks', return_value=[]), \
             patch.object(cleanup, 'active_port_lock', return_value=None), \
             patch.object(cleanup, 'read_json', return_value=tabs), patch.object(cleanup, 'urlopen') as close:
            result = cleanup.cleanup_port(9222, dry_run=False, max_per_category=1)
            self.assertEqual(result['closed_count'], 1)
            self.assertEqual(result['kept_count'], 1)
            close.assert_called_once()

    def test_unavailable_process_inspection_defers_cleanup(self):
        with patch.object(cleanup.subprocess, 'run', side_effect=OSError('unavailable')):
            self.assertEqual(cleanup.active_browser_tasks(), ['process_inspection_unavailable'])

    def test_all_verification_tabs_survive_idle_cleanup(self):
        tabs = [dict(type='page', id=str(n), title='验证中心',
                     url='https://verify.meituan.com/v2/app/general_page?requestCode=private') for n in range(2)]
        tabs += [dict(type='page', id='login', title='美团外卖商家版',
                      url='https://e.waimai.meituan.com/new_fe/login_gw#/login')]
        with patch.object(cleanup, 'active_browser_tasks', return_value=[]), \
             patch.object(cleanup, 'active_port_lock', return_value=None), \
             patch.object(cleanup, 'read_json', return_value=tabs), patch.object(cleanup, 'urlopen') as close:
            result = cleanup.cleanup_port(9222, dry_run=False, max_per_category=1)
        self.assertEqual(result['closed_count'], 0)
        self.assertEqual(result['kept_count'], 3)
        close.assert_not_called()

    def test_activity_audit_and_eleme_fleet_are_protected(self):
        commands = '\n'.join([
            '/opt/venv/bin/python /path/scripts/collect_activity_audit.py',
            '/usr/local/bin/node /path/scripts/eleme-fleet.mjs',
        ])
        with patch.object(cleanup.subprocess, 'run', return_value=SimpleNamespace(stdout=commands)):
            self.assertEqual(
                cleanup.active_browser_tasks(),
                ['collect_activity_audit.py', 'eleme-fleet.mjs'],
            )

    def test_active_eleme_browser_lock_skips_port_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_root = Path(tmp)
            lock_dir = lock_root / '9223.lock'
            lock_dir.mkdir()
            (lock_dir / 'owner.json').write_text(
                json.dumps({'pid': os.getpid(), 'owner': '双平台活动只读巡检', 'at': time.time()}, ensure_ascii=False),
                encoding='utf-8',
            )
            with patch.object(cleanup, 'LOCK_ROOT', lock_root), \
                 patch.object(cleanup, 'active_browser_tasks', return_value=[]), \
                 patch.object(cleanup, 'read_json') as read:
                result = cleanup.cleanup_port(9223, dry_run=False, max_per_category=1)
                self.assertTrue(result['skipped'])
                self.assertEqual(result['reason'], 'browser_lock_held')
                self.assertEqual(result['lock_owner']['owner'], '双平台活动只读巡检')
                read.assert_not_called()

    def test_stale_eleme_browser_lock_does_not_block_cleanup(self):
        tabs = [dict(type='page', id=str(n), url='https://melody.shop.ele.me/app/shop/-1/dashboard', title='淘宝闪购') for n in range(2)]
        with tempfile.TemporaryDirectory() as tmp:
            lock_root = Path(tmp)
            lock_dir = lock_root / '9223.lock'
            lock_dir.mkdir()
            (lock_dir / 'owner.json').write_text(
                json.dumps({'pid': 99999999, 'owner': 'expired', 'at': time.time() - 3600}, ensure_ascii=False),
                encoding='utf-8',
            )
            with patch.object(cleanup, 'LOCK_ROOT', lock_root), \
                 patch.object(cleanup, 'active_browser_tasks', return_value=[]), \
                 patch.object(cleanup, 'read_json', return_value=tabs), \
                 patch.object(cleanup, 'urlopen') as close:
                result = cleanup.cleanup_port(9223, dry_run=False, max_per_category=1)
                self.assertFalse(result.get('skipped', False))
                self.assertEqual(result['closed_count'], 1)
                close.assert_called_once()


if __name__ == '__main__':
    unittest.main()

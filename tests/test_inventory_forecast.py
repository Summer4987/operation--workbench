"""Stock forecasts against a temporary ledger, without sending notifications."""
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'inventory-board'))
from app import db, main


class ForecastTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        target = patch.object(db, 'DB_PATH', Path(tmp.name) / 'stock.sqlite3')
        target.start()
        self.addCleanup(target.stop)
        db.init_db()
        self.today = datetime.now(timezone(timedelta(hours=8))).date()
        with db.connect() as conn:
            conn.execute("INSERT INTO products(sku,name,updated_at) VALUES('X','测试','now')")

    def record(self, age, qty, source='cloud_order', store='门店', key=None):
        day = (self.today - timedelta(days=age)).isoformat()
        kind = 'outbound' if qty < 0 else 'inbound'
        with db.connect() as conn:
            num = conn.execute('SELECT COUNT(*) FROM movements').fetchone()[0] + 1
            batch = db.create_import(conn, file_hash=str(num), filename='test', movement_type=kind, source=source)
            db.finish_import(conn, batch, status='success', line_count=1)
            conn.execute("""INSERT INTO movements(import_file_id,row_key,movement_type,sku,name,
                         quantity,signed_quantity,store_name,document_date,created_at)
                         VALUES(?,?,?,'X','测试',?,?,?,?,?)""",
                         (batch, key or str(num), kind, abs(qty), qty, store, day, day))
        return num

    def test_windows_and_exclusions(self):
        self.record(7, -7)
        self.record(30, -23)
        self.record(31, -5)
        self.record(0, -10)
        self.record(3, -12, 'stocktake_adjustment')
        self.record(3, -2, 'manual_upload', '')
        original = self.record(1, -4)
        self.record(1, 4, 'order_cancellation', key=f'hash:restore:{original}')
        self.record(60, 83)
        result = main.summary()
        item = result['items'][0]
        self.assertEqual(item['balance'], 24)
        f = item['forecast']
        self.assertEqual((f['week'], f['month'], f['excluded']), (7, 30, 2))
        self.assertEqual((f['daily'], f['safe_days'], f['lead_days']), (1, 20, 7))
        self.assertEqual(f['runout'], (self.today + timedelta(days=24)).isoformat())
        self.assertEqual(f['reorder'], (self.today + timedelta(days=13)).isoformat())
        self.assertEqual(result['stats']['due_count'], 0)
        self.assertNotIn('forecast', db.inventory_summary()[0])
        main.update_lead_days('X', {'lead_days': 20})
        db.init_db()
        self.assertEqual(main.summary()['stats']['due_count'], 1)
        db.set_warning_threshold('X', -1)
        self.assertEqual(main.summary()['stats']['due_count'], 0)
        self.assertIsNone(main.summary()['items'][0]['forecast']['reorder'])

    def test_no_history_and_invalid_lead(self):
        self.record(2, 3)
        f = main.summary()['items'][0]['forecast']
        self.assertIsNone(f['safe_days'])
        self.assertIsNone(f['runout'])
        self.assertFalse(f['due'])
        for bad in (-1, 366, True, '3', 1.5, None):
            with self.assertRaises(main.HTTPException):
                main.update_lead_days('X', {'lead_days': bad})
        self.record(3, -14)
        f = main.summary()['items'][0]['forecast']
        self.assertEqual(f['safe_days'], 0)
        self.assertAlmostEqual(f['daily'], 1.08)
        self.assertEqual(f['reorder'], self.today.isoformat())


if __name__ == '__main__':
    unittest.main()

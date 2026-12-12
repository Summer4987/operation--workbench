"""Run the actual route and notification queries against an isolated stock ledger."""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'inventory-board'))
from app import db, main


class InventoryThresholdTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for target in (patch.object(db, 'DB_PATH', Path(tmp.name) / 'stock.sqlite3'),
                       patch.object(main, '_write_inventory_warning_log')):
            target.start()
            self.addCleanup(target.stop)
        db.init_db()
        with db.connect() as conn:
            conn.execute("INSERT INTO products(sku, name, updated_at) VALUES('TEST','测试商品','now')")
            self.source = db.create_import(conn, file_hash='TEST', filename='test', movement_type='outbound')

    def save(self, value):
        return asyncio.run(main.update_warning('TEST', {'warning_threshold': value}))

    def check_balance(self, balance, expected):
        with db.connect() as conn:
            conn.execute('DELETE FROM movements')
            conn.execute("""INSERT INTO movements(import_file_id,row_key,movement_type,sku,name,quantity,signed_quantity,created_at)
                            VALUES(?,'1','outbound','TEST','测试商品',?,?,'now')""",
                         (self.source, abs(balance), balance))
        self.assertEqual(main.summary()['stats']['warning_count'], expected)
        self.assertEqual(len(db.inventory_warning_items(['TEST'])), expected)
        self.assertEqual(len(main._all_inventory_warning_items()), expected)

    def test_negative_one_is_a_threshold(self):
        self.assertEqual(self.save(-1)['status'], 'success')
        self.assertEqual(main.summary()['items'][0]['warning_threshold'], -1)
        for balance, expected in ((1,0),(0,0),(-0.5,0),(-1,1),(-2,1)):
            self.check_balance(balance, expected)
        self.save(0)
        self.check_balance(0,1)
        self.save(3)
        self.check_balance(3,1)
        self.check_balance(4,0)

    def test_invalid_does_not_replace_threshold(self):
        self.save(-1)
        for value in [-2, -0.5, 'NaN', 'Infinity', '', None]:
            with self.assertRaises(main.HTTPException) as caught:
                self.save(value)
            self.assertEqual(caught.exception.status_code, 400)
        self.assertEqual(main.summary()['items'][0]['warning_threshold'], -1)


if __name__ == '__main__':
    unittest.main()

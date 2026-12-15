import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'inventory-board'))
from app import db, main


class InventoryLayoutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        target = patch.object(db, 'DB_PATH', Path(tmp.name) / 'stock.sqlite3')
        target.start()
        self.addCleanup(target.stop)
        db.init_db()
        with db.connect() as conn:
            conn.executemany("INSERT INTO products(sku,name,updated_at) VALUES(?,?, 'now')",
                             [(sku, sku) for sku in db.DEFAULT_LAYOUT["order"]])

    def test_shared_layout(self):
        original = main.summary()
        layout = original["layout"]
        self.assertEqual(len(set(layout["order"])), 24)
        self.assertEqual(layout["rowStarts"], [layout["order"][14]])
        edited = dict(layout, order=layout["order"][::-1], rowStarts=[])
        saved = main.update_layout(edited)
        db.init_db()
        self.assertEqual(main.summary()["layout"], saved)
        with self.assertRaises(main.HTTPException) as error:
            main.update_layout(layout)
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(main.summary()["layout"], saved)
        main.update_layout(dict(revision=saved["revision"], reset=True))
        self.assertEqual(main.summary(), dict(original, layout=dict(layout, revision=3)))

    def test_invalid_layout(self):
        layout = db.inventory_layout()
        for data in [dict(order=[]), dict(order=layout["order"]*2), dict(rowStarts=["unknown"])]:
            with self.assertRaises(main.HTTPException):
                main.update_layout({**layout, **data})
        self.assertEqual(db.inventory_layout(), layout)

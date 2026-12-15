import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import memory
import install


class Tests(unittest.TestCase):
    def test_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(memory,'ROOT',root),patch.object(memory,'DB',root/'test.db'):
                image = root/'chat.png'
                image.write_bytes(b'\x89PNG\r\n\x1a\nabc')
                page = dict(image=str(image),lines=[dict(t="安排明天的行程")])
                src = root/'scan_results.json'
                src.write_text(json.dumps(dict(ok=True,window=dict(end='2026-12-15 21:46'),
                    results=[dict(title='测试',pages=[page,page])])))
                self.assertEqual(memory.archive(src)['added'],1)
                self.assertEqual(memory.archive(src)['added'],0)
                self.assertEqual(len(memory.search('明天')['items']),1)
                self.assertFalse(memory.search('测试',end_date='2026-12-14')['items'])
                with sqlite3.connect(memory.DB) as db:
                    self.assertEqual(db.execute('SELECT raw FROM scans').fetchone()[0],src.read_bytes())
                    self.assertEqual(db.execute('SELECT count(*) FROM images').fetchone()[0],1)
                src.write_text('{"ok":false}')
                with self.assertRaises(ValueError):
                    memory.archive(src)

    def test_hook(self):
        src = 'def main():\n    out_json = os.path.join(args.out_dir, "scan_results.json")\n'+install.ANCHOR+'        pass\n'
        self.assertEqual(install.patch(install.patch(src)).count(install.HOOK),1)

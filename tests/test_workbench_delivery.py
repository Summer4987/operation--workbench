import unittest
from scripts.workbench_delivery import configure


class Delivery(unittest.TestCase):
    def test_protected_revalidation(self):
        policy='add_header Cache-Control "no-store, no-cache, must-revalidate" always;'
        source=''.join('    location '+name+' {\n        auth_request /_operation_auth;\n        '+policy+'\n        expires -1;\n    }\n'
                       for name in ('= /operation-workbench/workbench-data.js','/operation-workbench/'))
        text=configure(source)
        self.assertEqual(text,configure(text))
        self.assertEqual(text.count('auth_request /_operation_auth;'),2)
        self.assertEqual(text.count('gzip on;'),2)
        self.assertEqual(text.count(policy),1)
        self.assertIn('private, no-cache, must-revalidate',text)
        self.assertIn('Vary "Cookie"',text)
        with self.assertRaises(ValueError):
            configure(source.replace('auth_request /_operation_auth;', ''))

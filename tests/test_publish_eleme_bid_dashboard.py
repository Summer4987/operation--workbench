import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import publish_eleme_bid_dashboard as feed


class DashboardPublisherTests(unittest.TestCase):
    def test_read_only_projection_and_retries(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(feed.subprocess, 'run') as call:
            root = Path(folder)
            source = root / 'outputs/eleme_bid_fleet/latest.json'
            source.parent.mkdir(parents=True)
            source.write_text(json.dumps(dict(generatedAt=1, stores=[dict(name='甲', bid=65, cookie='secret')])))
            original = feed.build
            with patch.object(feed, 'build', lambda path: original(path, root / 'events')):
                call.side_effect = TimeoutError
                with self.assertRaises(TimeoutError):
                    feed.publish(root)
                call.side_effect = None
                feed.publish(root)
                feed.publish(root)
                self.assertEqual(call.call_count, 2)
                data = json.loads(call.call_args.kwargs['input'])
                self.assertEqual(data['stores'], [{'name': '甲', 'bid': 65}])
                source.write_text('{"generatedAt":2,"stores":[]}')
                feed.publish(root)
                self.assertEqual(call.call_count, 3)
                with patch.object(feed, 'closed_stores', return_value={'甲'}):
                    feed.publish(root)
                    feed.publish(root)
                    self.assertEqual(call.call_count, 4)

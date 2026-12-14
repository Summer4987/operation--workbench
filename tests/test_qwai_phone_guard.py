from datetime import datetime
from unittest import TestCase
from unittest.mock import patch

from scripts import qwai_phone_overlay_guard as guard


class RebootGuardTest(TestCase):
    def simulate(self, day=14, minute=41, uptime="200", secure="false",
                 app="com.tencent.wework", after="false"):
        def policy(show):
            return f"KeyguardServiceDelegate\n showing={show}\n secure={secure}\n bootCompleted=true\n KeyguardStateMonitor"
        replies = [uptime, policy("true"), f" topResumedActivity=ActivityRecord{{a u0 {app}/.Main}}", "", policy(after)]
        with patch.object(guard, "run", side_effect=replies) as run, patch.object(guard.time, "sleep"):
            guard.recover_weekly_lock("phone", datetime(2026, 12, day, 4, minute))
            return [call.args[-1] for call in run.call_args_list]

    def test_readback(self):
        self.assertEqual(self.simulate()[-2:], ["dismiss-keyguard", "policy"])
        with self.assertRaises(RuntimeError):
            self.simulate(after="true")

    def test_skip(self):
        for args in [dict(day=15), dict(minute=52), dict(uptime="9999"), dict(uptime=""),
                     dict(secure="true"), dict(secure="unknown"), dict(app="other")]:
            self.assertNotIn("dismiss-keyguard", self.simulate(**args))

    def test_other_device(self):
        with patch.object(guard, "usb_serial", return_value="other"), patch.object(guard, "run") as run:
            with self.assertRaises(RuntimeError):
                guard.check("phone")
            run.assert_not_called()

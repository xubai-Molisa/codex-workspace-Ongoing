import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from workbench import overnight, store


@unittest.skipUnless(os.name=="nt","Windows scheduled alarm")
class WakeTimerTests(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home=root/".workbench"
        self.enterContext(patch.object(store,"ROOT",root))
        self.enterContext(patch.object(store,"HOME",home))
        self.enterContext(patch.object(store,"DB",home/"workbench.sqlite3"))
        self.clock=self.enterContext(patch.object(overnight.time,"time",return_value=1000))
        self.run=self.enterContext(patch.object(overnight.subprocess,"run",
                             return_value=subprocess.CompletedProcess([],0,b"",b"")))
        store.init()
        self.task=store.create("fixture",root)

    def test_first_deadline_is_armed_once_and_cancel_clears(self):
        store.update(self.task,"quota_wait",wake=1500)
        overnight.sync_wake()
        cmd=self.run.call_args.args[0]
        self.assertEqual(cmd[cmd.index("-At")+1],"1500")
        self.assertEqual(cmd[cmd.index("-ExecutionPolicy")+1],"RemoteSigned")
        self.assertEqual(store.setting("wake_alarm"),"1500")
        overnight.sync_wake()
        self.assertEqual(self.run.call_count,1)
        store.action(self.task,"cancel")
        overnight.sync_wake()
        self.assertIn("clear",self.run.call_args.args[0])
        self.assertEqual(store.setting("wake_alarm"),"0")

    def test_guard_does_not_cancel_imminent_callback(self):
        store.update(self.task,"quota_wait",wake=1003)
        store.configure("wake_alarm","1003")
        overnight.sync_wake()
        self.run.assert_not_called()
        self.clock.return_value=1006
        store.configure("wake_alarm_fired","1005")
        overnight.sync_wake()
        self.assertIn("clear",self.run.call_args.args[0])

    def test_registration_failure_remains_visible_and_retries(self):
        store.update(self.task,"quota_wait",wake=1500)
        self.run.return_value=subprocess.CompletedProcess([],1,b"",b"permission problem")
        overnight.sync_wake()
        self.assertIn("permission problem",store.setting("wake_alarm_error"))
        self.assertFalse(store.setting("wake_alarm"))
        self.clock.return_value=1050
        self.run.return_value=subprocess.CompletedProcess([],0,b"",b"")
        overnight.sync_wake()
        self.assertEqual(store.setting("wake_alarm"),"1500")

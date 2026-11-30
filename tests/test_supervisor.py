import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from workbench import engine as e, store as st


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        tmp=self.enterContext(tempfile.TemporaryDirectory())
        self.root=Path(tmp)
        self.enterContext(patch.object(st,"HOME",self.root))
        self.enterContext(patch.object(st,"DB",self.root/"workbench.sqlite3"))
        st.init()
        self.task=st.create("two steps",tmp)

    def test_restart_real_processes(self):
        script="""from workbench import engine as e,store as s
import sys
from workbench.rpc import Codex
def run(task,**kwargs):
    original(task,lambda: Codex([sys.executable,'tests/fake_server.py']))
original=e.run
e.run=run
e.serve()"""
        def launch():
            return subprocess.Popen([sys.executable,"-c",script],cwd=st.ROOT,
                   env={**os.environ,"WORKBENCH_DATA":str(self.root)},stdout=subprocess.DEVNULL)
        def wait(state):
            deadline=time.time()+15
            while time.time()<deadline:
                if st.get(self.task)["state"]==state:
                    return
                time.sleep(.05)
            self.fail(st.get(self.task))
        first=launch()
        try:
            wait("quota_wait")
            self.assertIsNone(first.poll())
            self.assertEqual(st.get(self.task)["thread"],"fixture-thread")
            self.assertIn("done-one",st.get(self.task)["checkpoint"])
        finally:
            first.kill()
            first.wait()
        second=launch()
        try:
            wait("completed")
            self.assertEqual(st.get(self.task)["resumes"],1)
            self.assertTrue((self.root/"done-two").exists())
        finally:
            st.configure("stop","1")
            second.wait(10)

    def test_windows_and_errors(self):
        class Service:
            def call(self,*_,**kw):
                return {"rateLimits":{"primary":{"usedPercent":100,"resetsAt":900},
                                      "secondary":{"usedPercent":100,"resetsAt":950}}}
        self.assertEqual(e.quota(Service()),(True,950))
        self.assertEqual(e.category({"codexErrorInfo":"unauthorized"}),"needs_user")
        self.assertEqual(e.category({"codexErrorInfo":{"httpConnectionFailed":{"httpStatusCode":429}}}),"network")
        self.assertEqual(e.category({"message":"something unexpected"}),"failed")
        e.defer(self.task,"offline","network")
        self.assertEqual(st.get(self.task)["state"],"retry_wait")
        st.action(self.task,"pause")
        e.run(self.task,lambda:self.fail("paused task ran"))
        st.action(self.task,"cancel")
        with self.assertRaises(ValueError):
            st.action(self.task,"resume")

    def test_ambiguous_side_effect(self):
        class Service:
            def call(self,*_,**kw):
                return {"thread":{"turns":[{"id":"turn","status":"interrupted","items":[{"type":"mcpToolCall"}]}]}}
        st.update(self.task,"recovering",thread="thread",turn="turn")
        e.recover(self.task,Service())
        self.assertEqual(st.get(self.task)["state"],"needs_user")

    def test_two_owners(self):
        with e.lock(), self.assertRaises(OSError), e.lock():
            self.fail("duplicate was allowed")

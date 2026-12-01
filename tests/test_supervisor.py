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
e.serve(server_factory=lambda: Codex([sys.executable,'tests/fake_server.py']),probe_period=.25)"""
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

    def test_early_reset_unblocks_only_quota_waiters(self):
        class Snapshot:
            def call(self,*a,**k):
                return {"rateLimits":{"primary":{"usedPercent":1,"resetsAt":time.time()+18000},
                                      "secondary":{"usedPercent":75,"resetsAt":time.time()+604800}}}
        other=st.create("manual pause",self.root)
        st.update(other,"paused",wake=321)
        st.update(self.task,"quota_wait",wake=time.time()+15000,error="usage limit hit in turn")
        st.configure("blocked_quota_"+self.task,"1")
        e.quota(Snapshot())
        self.assertEqual(st.get(self.task)["wake"],0)
        self.assertEqual(st.get(other)["state"],"paused")

    def test_week_still_exhausted(self):
        class Snapshot:
            def call(self,*a,**k):
                return {"rateLimits":{"primary":{"usedPercent":0,"resetsAt":900},
                                      "secondary":{"usedPercent":100,"resetsAt":2222}}}
        st.update(self.task,"quota_wait",wake=2222,error="官方账户窗口已用尽")
        self.assertEqual(e.quota(Snapshot()),(True,2222))
        self.assertEqual(st.get(self.task)["wake"],2222)

    def test_completed_milestone_queues_next(self):
        from workbench import agenda
        agenda.register(self.task,[("one","do one",["one.txt"]),("two","do two",["two.txt"])])
        result=json.dumps({"status":"completed","checkpoint":"check","result":"ok"})
        e.finish(self.task,result)
        self.assertEqual(st.get(self.task)["state"],"queued")
        (self.root/"one.txt").write_text("one")
        e.finish(self.task,result)
        self.assertEqual(st.get(self.task)["goal"],"do two")
        (self.root/"two.txt").write_text("two")
        e.finish(self.task,result)
        self.assertEqual(st.get(self.task)["state"],"completed")

    def test_late_quota_error_preserves_cancel(self):
        st.action(self.task,"cancel")
        e.defer(self.task,"quota response arrived late","quota",reset=time.time()+600)
        self.assertEqual(st.get(self.task)["state"],"cancelled")
        self.assertEqual(st.rows("SELECT * FROM quota_cycles"),[])

    def test_missing_thread_uses_durable_checkpoint(self):
        class Worker:
            def __enter__(self):return self
            def __exit__(self,*_):pass
            def call(self,method,params=None,**kwargs):
                if method=="account/rateLimits/read":return {"rateLimits":{"primary":{"usedPercent":0}}}
                if method=="thread/read":raise e.ProtocolError({"message":"thread not found"})
                if method=="thread/start":return {"thread":{"id":"replacement"}}
                if method=="turn/start":
                    assert "step one verified" in params["input"][0]["text"]
                    return {"turn":{"id":"turn"}}
            def event(self,timeout):
                return {"method":"turn/completed","params":{"turn":{"id":"turn","status":"completed",
                        "items":[{"type":"agentMessage","text":json.dumps({"status":"completed","result":"ok","checkpoint":"done"})}]}}}
        st.update(self.task,thread="missing",checkpoint="step one verified")
        e.run(self.task,Worker)
        t=st.get(self.task)
        self.assertEqual((t["state"],t["previous_thread"],t["thread"]),("completed","missing","replacement"))

    def test_quota_without_reset_backoff_and_hint(self):
        e.defer(self.task,"no reset","quota")
        first=st.get(self.task)["wake"]
        e.defer(self.task,"no reset","quota")
        self.assertGreater(st.get(self.task)["wake"],first)
        hint=time.time()+3000
        st.configure("reset_hint",hint)
        e.defer(self.task,"no reset","quota")
        self.assertEqual(st.get(self.task)["wake"],hint)

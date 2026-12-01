from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import desktop,engine,store


class Session:
    def __init__(self,root):
        self.cwd=root
        self.tip={"id":"first","status":"inProgress"}
        self.calls=[]
    def __enter__(self):return self
    def __exit__(self,*_):pass
    def call(self,method,params=None,**_):
        self.calls.append((method,params))
        if method=="thread/read":return {"thread":{"status":{"type":"notLoaded"},"cwd":str(self.cwd)}}
        if method=="thread/turns/list":return {"data":[self.tip]}
        if method=="account/rateLimits/read":return {"rateLimits":{"primary":{"usedPercent":10}}}
        if method=="thread/resume":return {"sandbox":{"type":"readOnly"}}
        if method=="turn/start":return {"turn":{"id":"second"}}
        raise AssertionError(method)
    def event(self,timeout):
        self.tip={"id":"second","status":"completed"}
        return {"method":"turn/completed","params":{"turn":{**self.tip,
                 "items":[{"type":"agentMessage","text":"项目结果"}]}}}


class DesktopWatchTests(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store,"HOME",root))
        self.enterContext(patch.object(store,"DB",root/"database"))
        store.init()
        self.server=Session(root)
        self.task=desktop.watch("original",root,lambda:self.server)
        self.failure={"id":"first","status":"failed","error":{"codexErrorInfo":"usageLimitExceeded"}}

    def test_active_pause_completion_and_network_stay_passive(self):
        for status in ("inProgress","interrupted","completed","failed"):
            desktop.observe(self.task,{"id":"first","status":status,"error":{"codexErrorInfo":"unauthorized"}})
        self.assertEqual(store.get(self.task)["state"],"watching")
        self.assertFalse(any(m in {"turn/start","thread/resume"} for m,_ in self.server.calls))

    def test_quota_dispatches_original_once_with_native_reply(self):
        self.server.tip=self.failure
        desktop.observe(self.task,self.failure)
        engine.run(self.task,lambda:self.server)
        task=store.get(self.task)
        self.assertEqual((task["state"],task["thread"],task["result"]),("watching","original","项目结果"))
        starts=[p for m,p in self.server.calls if m=="turn/start"]
        self.assertEqual(len(starts),1)
        self.assertEqual(starts[0]["threadId"],"original")
        self.assertNotIn("outputSchema",starts[0])
        self.assertEqual(task["sandbox"],"read-only")
        desktop.observe(self.task,self.failure)
        self.assertEqual(store.get(self.task)["state"],"watching")

    def test_user_already_continued_and_paused_tasks_are_respected(self):
        desktop.observe(self.task,self.failure)
        self.server.tip={"id":"manual","status":"inProgress"}
        engine.run(self.task,lambda:self.server)
        self.assertEqual(store.get(self.task)["state"],"watching")
        self.assertFalse(any(m=="turn/start" for m,_ in self.server.calls))
        store.action(self.task,"pause")
        desktop.observe(self.task,{**self.failure,"id":"new"})
        self.assertEqual(store.get(self.task)["state"],"paused")

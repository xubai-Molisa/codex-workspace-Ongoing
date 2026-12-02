from contextlib import nullcontext
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from workbench import bench, capabilities, engine, prepare, store


RECIPE = {"when":"固定一个应用输入", "steps":["找示例","做最小验收"], "check":"两组固定输入均通过",
          "limits":"仅核对入口", "next":"补一个边界样例",
          "sources":[{"repo":"org/tool","path":"README.md","use":"接口验证"}]}


class PreparationTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "HOME", root))
        self.enterContext(patch.object(store, "DB", root/"data"))
        store.init()
        capabilities.init()
        bench.init()
        prepare.init()

    def test_rotates_only_after_foreground_then_reuses_a_checked_card(self):
        user = store.create("先处理正式任务", store.HOME)
        self.assertIsNone(prepare.schedule())
        store.update(user, "completed")
        store.configure("idle_enabled", "0")
        self.assertIsNone(prepare.schedule())
        store.configure("idle_enabled", "1")
        first = prepare.schedule()
        self.assertIsNone(prepare.schedule())
        store.update(first, "completed", result=json.dumps(RECIPE))
        prepare.settle(lambda repo, path: {"url":f"https://github.com/{repo}/{path}","license":"unknown"})
        found = capabilities.search("新软件网站该如何启动")
        self.assertEqual(len(found),1)
        self.assertIn("准备路线",found[0]["name"])
        second = prepare.schedule()
        self.assertNotEqual(first,second)
        self.assertEqual([row["lane"] for row in prepare.overview()["recent"]],
                         ["数据与自动化","软件与集成"])

    def test_source_checks_pin_and_do_not_accept_traversal(self):
        head = Mock(return_value="f"*40)
        read = Mock(return_value=b"SPDX-License-Identifier: MIT\n")
        source = prepare.verify("org/tool","docs/start.md",head,read)
        self.assertEqual(source["license"],"MIT")
        self.assertIn("/blob/"+("f"*40)+"/",source["url"])
        prepare.verify("org/tool","docs/start.md",head,read)
        self.assertEqual((head.call_count,read.call_count),(1,2))
        for repo, path in (("org/tool","../start.md"),("https://other.com/u","readme"),("org/tool","/x")):
            with self.assertRaises(ValueError):
                prepare.verify(repo,path,head,read)

    def test_quota_wait_holds_its_lane_then_resumes_original_thread(self):
        task = prepare.schedule()
        store.update(task, thread="original",turn="initial",checkpoint="已找到入口")
        now = time.time()
        server = Mock()
        blocked = {"rateLimits":{"primary":{"usedPercent":100,"resetsAt":now+300}}}
        ready = {"rateLimits":{"primary":{"usedPercent":20,"resetsAt":now+10000}}}
        server.call.return_value = blocked
        engine.run(task,lambda: nullcontext(server))
        self.assertEqual(store.get(task)["state"],"quota_wait")
        self.assertIsNone(prepare.schedule())
        server.call.return_value = ready
        engine.quota(server)
        server.call.reset_mock()
        server.call.side_effect = [ready, {"thread":{"status":{"type":"idle"}}}, {},
                                   {"turn":{"id":"resumed"}}]
        result = json.dumps({"status":"completed","checkpoint":"验收完成","result":json.dumps(RECIPE)})
        server.event.side_effect = [{"method":"turn/completed","params":{"turn":{
            "id":"resumed","status":"completed","items":[{"type":"agentMessage","text":result}]}}}]
        engine.run(task,lambda: nullcontext(server))
        self.assertEqual(store.get(task)["thread"],"original")
        self.assertEqual(store.get(task)["resumes"],1)
        self.assertEqual(store.get(task)["state"],"completed")
        self.assertEqual(store.rows("SELECT old_thread=new_thread same FROM quota_cycles"),[{"same":1}])
        self.assertIsNotNone(prepare.schedule())

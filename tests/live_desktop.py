"""Two real native Codex turns; inject only the classification of the first turn for the watcher."""
import json
import os
from pathlib import Path
import queue
import secrets
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ["WORKBENCH_DATA"]=str(ROOT/".workbench"/"desktop-acceptance")
from workbench import chat_cleanup,desktop,engine,store
from workbench.rpc import Codex


def main():
    store.init()
    mark="watch-"+secrets.token_hex(6)
    with Codex() as native:
        thread=native.call("thread/start",{"cwd":str(ROOT),"sandbox":"read-only","approvalPolicy":"on-request"})["thread"]["id"]
        turn=native.call("turn/start",{"threadId":thread,"effort":"low","input":[{"type":"text","text":
            "不用工具。记住标记 "+mark+"，只回复这个标记。"}]})["turn"]["id"]
        deadline=time.monotonic()+100
        while time.monotonic()<deadline:
            try:m=native.event(2)
            except queue.Empty:continue
            if m.get("method")=="turn/completed":
                if m["params"]["turn"]["status"]!="completed":raise RuntimeError("native first turn failed")
                break
        else:raise TimeoutError("first turn")
    task=desktop.watch(thread,ROOT)
    failure={"id":turn,"status":"failed","error":{"codexErrorInfo":"usageLimitExceeded"}}
    class Inject(Codex):
        def call(self,method,params=None,**kw):
            result=super().call(method,params,**kw)
            if method=="thread/turns/list" and result["data"][0]["id"]==turn:
                result["data"][0].update(failure)
            return result
    desktop.observe(task,failure)
    store.update(task,goal="不用工具。精确输出上一轮我交给你的标记。")
    engine.run(task,Inject)
    with Codex() as inspect:
        saved=inspect.call("thread/read",{"threadId":thread,"includeTurns":True})["thread"]
    t=store.get(task)
    passed=t["state"]=="watching" and t["sandbox"]=="read-only" and t["thread"]==thread and t["resumes"]==1 and len(saved["turns"])==2 and (
          mark in engine.last_message(saved["turns"][-1]) and mark in t["result"])
    if passed:
        with Codex() as server:
            outcome, _ = chat_cleanup.archive_finished(server, thread, t["turn"])
        passed = outcome == "archived"
    print(json.dumps({"passed":passed,"thread":thread,"native_turns":len(saved["turns"]),"state":t["state"],
                      "resumes":t["resumes"],"sandbox":t["sandbox"],"injected":"quota classification only","error":t["error"]}))
    return 0 if passed else 1

if __name__=="__main__":sys.exit(main())

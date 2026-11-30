"""stdio fixture. Each launch represents an independent Codex worker."""
import json
import os
from pathlib import Path
import sys
import time

root=Path(os.environ["WORKBENCH_DATA"])
def send(obj):
    print(json.dumps(obj),flush=True)
def event(name,params):
    send({"method":name,"params":params})
for line in sys.stdin:
    m=json.loads(line)
    name=m.get("method")
    if "id" not in m:
        continue
    result={}
    if name=="account/rateLimits/read":
        reset=float((root/"reset").read_text()) if (root/"reset").exists() else 0
        result={"rateLimits":{"primary":{"usedPercent":100 if reset>time.time() else 10,"resetsAt":reset}}}
    if name.startswith("thread/"):
        result={"thread":{"id":"fixture-thread","status":{"type":"idle"},"turns":[]}}
        if name=="thread/resume" and m["params"]["threadId"]!="fixture-thread":
            sys.exit(3)
    if name=="turn/start":
        result={"turn":{"id":"two" if (root/"done-one").exists() else "one"}}
    send({"id":m["id"],"result":result})
    if name=="turn/start":
        turn=result["turn"]["id"]
        if turn=="one":
            (root/"done-one").open("x").close()
            (root/"reset").write_text(str(time.time()+3))
            event("item/completed",{"turnId":turn,"item":{"type":"fileChange","id":"first","changes":[{"path":"done-one"}]}})
            event("turn/completed",{"turn":{"id":turn,"status":"failed","error":{"codexErrorInfo":"usageLimitExceeded","message":"fixture"}}})
        else:
            assert (root/"done-one").is_file()
            (root/"done-two").open("x").close()
            event("item/completed",{"turnId":turn,"item":{"type":"agentMessage","text":json.dumps(
                {"status":"completed","checkpoint":"two","result":"passed"})}})
            event("turn/completed",{"turn":{"id":turn,"status":"completed"}})

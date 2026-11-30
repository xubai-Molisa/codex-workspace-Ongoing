"""Run two harmless model turns across independent app-server processes."""
import json
from pathlib import Path
import secrets
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from workbench import engine, store as st

if __name__=="__main__":
    st.init()
    marker="CAW-"+secrets.token_hex(5)
    task=st.create("这是续跑验收。记住标记 "+marker+"。不用工具，在 result 写入该标记并完成。",
                   st.ROOT,kind="acceptance",sandbox="read-only")
    print("task",task,flush=True)
    engine.run(task)
    first=st.get(task)
    print("first",first["state"],first["error"][:900],flush=True)
    if first["state"]!="completed" or marker not in first["result"]:
        sys.exit(1)
    st.update(task,"queued",goal="不用工具。在 result 写出我在上一个轮次给你的标记，并完成。",checkpoint="")
    engine.run(task)
    second=st.get(task)
    ok=second["thread"]==first["thread"] and second["state"]=="completed" and marker in second["result"]
    print(json.dumps(dict(ok=ok,thread=second["thread"],task=task,state=second["state"],error=second["error"],
                          usage=st.rows("SELECT tokens,duration FROM usage WHERE task=?", (task,))),ensure_ascii=False))
    sys.exit(0 if ok else 1)

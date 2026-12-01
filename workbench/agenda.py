"""A durable sequence of project milestones sharing one checkout and Codex thread."""
from pathlib import Path
import json
import time

from . import store as st


def init():
    with st.db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS milestones(task TEXT,seq INTEGER,title TEXT,
             goal TEXT,files TEXT,done REAL,attempts INTEGER DEFAULT 0,PRIMARY KEY(task,seq))""")


def register(task,items):
    root=Path(st.get(task)["cwd"]).resolve()
    init()
    with st.db() as c:
        for i,(title,goal,files) in enumerate(items):
            if any(not (root/name).resolve().is_relative_to(root) for name in files):
                raise ValueError("验收产物须位于任务工作区")
            c.execute("INSERT OR IGNORE INTO milestones(task,seq,title,goal,files) VALUES(?,?,?,?,?)",
                      (task,i,title,goal,json.dumps(files)))


def advance(task,checkpoint,result):
    """Advance and persist the next prompt in the same SQLite transaction."""
    init()
    with st.db() as c:
        c.execute("BEGIN IMMEDIATE")
        t=c.execute("SELECT cwd,state,intent FROM tasks WHERE id=?",(task,)).fetchone()
        if t["state"] in {"paused","cancelled"} or t["intent"] in {"pause","cancel"}:
            if t["intent"]:
                state="paused" if t["intent"]=="pause" else "cancelled"
                c.execute("UPDATE tasks SET state=?,intent='',updated=? WHERE id=?",(state,time.time(),task))
                st.log(c,task,state)
            return True
        m=c.execute("SELECT * FROM milestones WHERE task=? AND done IS NULL ORDER BY seq LIMIT 1",(task,)).fetchone()
        if not m:return False
        root=Path(t["cwd"]).resolve()
        missing=[p for p in json.loads(m["files"]) if not (root/p).is_file() or
                 not (root/p).resolve().is_relative_to(root) or (root/p).stat().st_size==0]
        now=time.time()
        if missing:
            c.execute("UPDATE milestones SET attempts=attempts+1 WHERE task=? AND seq=?",(task,m["seq"]))
            state="queued" if m["attempts"]<2 else "needs_user"
            note="待验收产物缺失："+", ".join(missing)
            c.execute("UPDATE tasks SET state=?,goal=?,checkpoint=?,result=?,error=?,updated=? WHERE id=?",
                      (state,m["goal"],checkpoint+"\n"+note,result,note,now,task))
            st.log(c,task,state,note)
            return True
        c.execute("UPDATE milestones SET done=? WHERE task=? AND seq=?",(now,task,m["seq"]))
        st.log(c,task,"milestone",m["title"])
        nxt=c.execute("SELECT goal,title FROM milestones WHERE task=? AND done IS NULL ORDER BY seq LIMIT 1",(task,)).fetchone()
        if nxt:
            c.execute("""UPDATE tasks SET state='queued',goal=?,checkpoint=?,result=?,updated=?,wake=0,
                         error='',retries=0 WHERE id=?""",(nxt["goal"],checkpoint,result,now,task))
            st.log(c,task,"queued",nxt["title"])
        else:
            c.execute("""UPDATE tasks SET state='completed',checkpoint=?,result=?,updated=?,wake=0,
                         error='',retries=0 WHERE id=?""",(checkpoint,result,now,task))
            st.log(c,task,"completed",m["title"])
        return True


def reconcile():
    init()
    for row in st.rows("""SELECT DISTINCT t.id,t.result,t.checkpoint FROM tasks t JOIN milestones m ON t.id=m.task
                   WHERE t.state='completed' AND m.done IS NULL"""):
        advance(row["id"],row["checkpoint"],row["result"])

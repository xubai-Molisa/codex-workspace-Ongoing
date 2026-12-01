"""Passively follow an explicitly selected desktop chat. Its latest turn is the authority."""
import time
from pathlib import Path

from . import store as st
from .rpc import Codex,ProtocolError


PROMPT = "继续本聊天中用户已授权的原工程。从现有文件、已完成的操作和检查点接续，核实验收结果。达到用户要求后结束。"


def init():
    with st.db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS desktop_watches(task TEXT PRIMARY KEY,
                  armed REAL,handled TEXT,failed TEXT,checked REAL,error TEXT DEFAULT '')""")


def latest(server,thread):
    turns=server.call("thread/turns/list",{"threadId":thread,"limit":1,
                        "sortDirection":"desc","itemsView":"notLoaded"})["data"]
    return turns[0] if turns else {}


def limited(turn):
    return turn.get("status")=="failed" and (turn.get("error") or {}).get("codexErrorInfo")=="usageLimitExceeded"


def watch(thread,cwd,server_factory=Codex):
    init()
    with server_factory() as server:
        info=server.call("thread/read",{"threadId":thread})["thread"]
        current=latest(server,thread)
    if Path(info["cwd"]).resolve()!=Path(cwd).resolve():
        raise ValueError("指定的目录与这个聊天不一致")
    found=st.rows("SELECT * FROM tasks WHERE thread=?",(thread,))
    if found:
        if found[0]["kind"]!="desktop":raise ValueError("聊天已有托管者")
        return found[0]["id"]
    now=time.time()
    # Use a single transaction. A live chat is only observed until a new genuine quota failure.
    import uuid
    task=uuid.uuid4().hex[:16]
    with st.db() as c:
        c.execute("""INSERT INTO tasks(id,goal,cwd,kind,state,thread,created,updated,attached,priority)
                     VALUES(?,?,?,'desktop','watching',?,?,?,1,1)""",
                  (task,PROMPT,str(Path(cwd).resolve()),thread,now,now))
        c.execute("INSERT INTO desktop_watches(task,armed,handled,checked) VALUES(?,?,?,?)",
                  (task,now,"",now))
        st.log(c,task,"watching","已登记原聊天。当前最新一轮："+str(current.get("status","未知")))
    return task


def observe(task,turn):
    if not limited(turn):return
    with st.db() as c:
        c.execute("BEGIN IMMEDIATE")
        watch=c.execute("SELECT w.handled,t.state FROM desktop_watches w JOIN tasks t ON w.task=t.id WHERE w.task=?",(task,)).fetchone()
        if not watch or watch["state"]!="watching" or watch["handled"]==turn["id"]:return
        c.execute("UPDATE desktop_watches SET failed=?,handled=?,checked=?,error='' WHERE task=?",
                  (turn["id"],turn["id"],time.time(),task))
        c.execute("""UPDATE tasks SET state='queued',wake=0,retries=0,error='',updated=? WHERE id=?""",(time.time(),task))
        st.log(c,task,"desktop_quota","原聊天轮次 "+turn["id"])


class WatchPoller:
    def __init__(self):
        self.server=None
        self.next=0

    def poll(self):
        if time.monotonic()<self.next:return
        self.next=time.monotonic()+15
        watches=st.rows("SELECT id,thread FROM tasks WHERE kind='desktop' AND state='watching'")
        if not watches:return
        for row in watches:
            try:
                if self.server is None:self.server=Codex()
                turn=latest(self.server,row["thread"])
                observe(row["id"],turn)
                with st.db() as c:
                    c.execute("UPDATE desktop_watches SET checked=?,error='' WHERE task=?",(time.time(),row["id"]))
            except (OSError,ProtocolError,TimeoutError) as exc:
                with st.db() as c:
                    c.execute("UPDATE desktop_watches SET checked=?,error=? WHERE task=?",
                              (time.time(),st.clean(exc),row["id"]))
                if self.server:self.server.close()
                self.server=None
                break


def eligible(task,server):
    row=st.rows("SELECT failed FROM desktop_watches WHERE task=?",(task["id"],))
    if not row:return False
    turn=latest(server,task["thread"])
    if limited(turn) and row[0]["failed"]==turn["id"]:return True
    st.worker_update(task["id"],"watching",wake=0,error="",intent="")
    return False


def remember_failure(task,turn):
    with st.db() as c:
        c.execute("UPDATE desktop_watches SET failed=?,handled=? WHERE task=?",(turn,turn,task))

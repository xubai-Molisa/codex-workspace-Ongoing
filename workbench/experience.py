"""Learn project-specific test invocations from observed, successful tool runs."""
import hashlib
import json
from pathlib import Path
import re
import time

from . import capabilities as cap, store as st


def init():
    with st.db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS checks(task TEXT, turn TEXT, item TEXT, project TEXT,
                     command TEXT, exit_code INTEGER, duration_ms INTEGER, PRIMARY KEY(task,turn,item))""")
        c.execute("""CREATE TABLE IF NOT EXISTS experiments(id TEXT PRIMARY KEY,project TEXT,command TEXT,
                     candidate TEXT,task TEXT UNIQUE,status TEXT,reason TEXT,created REAL)""")


def known_check(command):
    # Retain only fixed, non-deploying test commands. Ignore surrounding shell wrappers.
    pattern=r"(?<![\w-])(python(?:\.exe)?\s+-m\s+(?:unittest\s+discover|pytest)|pytest|cargo\s+test|go\s+test\s+\./\.\.\.|npm\s+test)(?=\s|$|['\"])"
    m=re.search(pattern,command,re.I)
    return " ".join(m[1].lower().split()).replace("python.exe","python") if m else ""


def observe(task,turn,item):
    if item.get("type")!="commandExecution":
        return
    command=known_check(str(item.get("command","")))
    t=st.get(task)
    if not command or t["kind"] not in {"project","replay"}:
        return
    init()
    with st.db() as c:
        c.execute("INSERT OR IGNORE INTO checks VALUES(?,?,?,?,?,?,?)",
            (task,turn,item["id"],t["source_dir"] or t["cwd"],command,item.get("exitCode"),item.get("durationMs")))


def settle():
    for e in st.rows("""SELECT e.*,t.state FROM experiments e JOIN tasks t ON t.id=e.task WHERE
            e.status='testing' AND t.state IN ('completed','failed','cancelled','needs_user')"""):
        seen=st.rows("SELECT exit_code FROM checks WHERE task=? AND command=?",(e["task"],e["command"]))
        passed=any(r["exit_code"]==0 for r in seen) and e["state"]=="completed"
        reason="原始任务成功且独立副本复验通过" if passed else "独立复验缺少成功的工具事件"
        if passed:
            cap.register("项目回归命令 "+e["command"],e["id"][:12],e["project"],e["project"],
                         "运行测试、检查修改和回归："+e["command"],
                         {"command":e["command"],"observed_task":e["candidate"],"replay":e["task"],
                          "limits":"仅验证本项目当前环境中的调用方式"}, "项目内使用")
        with st.db() as c:
            c.execute("UPDATE experiments SET status=?,reason=? WHERE id=?",("accepted" if passed else "rejected",reason,e["id"]))


def schedule():
    from . import projects
    ranked=st.rows("""SELECT k.project,k.command,MAX(k.task) candidate,COUNT(*) attempts,
         SUM(CASE WHEN k.exit_code!=0 THEN 1 ELSE 0 END) failures,SUM(k.duration_ms) cost
         FROM checks k JOIN tasks t ON k.task=t.id WHERE t.kind='project' AND t.state='completed'
         GROUP BY k.project,k.command HAVING MAX(k.exit_code=0)=1
         ORDER BY failures DESC,attempts DESC,cost DESC""")
    for r in ranked:
        project=Path(r["project"])
        if not project.is_dir():continue
        version=hashlib.sha256((r["project"]+r["command"]+r["candidate"]).encode()).hexdigest()
        if st.rows("SELECT 1 FROM experiments WHERE id=?",(version,)):continue
        t=projects.submit("在当前隔离副本复验本项目的测试入口 "+r["command"]+
                          "。实际运行并检查测试确有执行。零测试、依赖失败、结果不明确均返回 needs_user。",
                          project,"replay")
        with st.db() as c:
            c.execute("INSERT INTO experiments VALUES(?,?,?,?,?,'testing','',?)",
                      (version,str(project),r["command"],r["candidate"],t,time.time()))
        return True
    return False

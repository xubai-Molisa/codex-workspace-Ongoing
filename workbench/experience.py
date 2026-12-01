"""Learn project-specific test invocations from observed, successful tool runs."""
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import shlex
import time

from . import capabilities as cap, store as st


def init():
    with st.db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS checks(task TEXT, turn TEXT, item TEXT, project TEXT,
                     command TEXT, exit_code INTEGER, duration_ms INTEGER, test_count INTEGER,
                     PRIMARY KEY(task,turn,item))""")
        if "test_count" not in {r[1] for r in c.execute("PRAGMA table_info(checks)")}:
            c.execute("ALTER TABLE checks ADD COLUMN test_count INTEGER")
        c.execute("""CREATE VIEW IF NOT EXISTS verified_checks AS SELECT * FROM checks WHERE exit_code=0
            AND (command NOT LIKE 'python -m unittest discover%' OR test_count>0)""")
        c.execute("""CREATE TABLE IF NOT EXISTS experiments(id TEXT PRIMARY KEY,project TEXT,command TEXT,
                     candidate TEXT,task TEXT UNIQUE,status TEXT,reason TEXT,created REAL)""")


def unittest_command(command):
    def split(value):
        lexer=shlex.shlex(value,posix=True)
        lexer.whitespace_split=True
        lexer.commenters=lexer.escape=""
        return list(lexer)
    try:
        args=split(command)
        if args and PureWindowsPath(args[0]).stem.lower() in {"powershell","pwsh","bash","sh","cmd"}:
            opts=[s.lower() for s in args[1:-1]]
            if (not opts or opts[-1] not in {"-command","-c","-lc","/c"} or
                    any(s not in {"-nologo","-noprofile","-noninteractive","/d","/s"} for s in opts[:-1])):
                return ""
            args=split(args[-1])
    except ValueError:
        return ""
    if len(args)<4 or args[0].lower() not in {"python","python.exe"} or args[1:4]!=["-m","unittest","discover"]:
        return ""
    options=iter(args[4:])
    result=["python","-m","unittest","discover"]
    for option in options:
        if option in {"-v","-q","-f","-b","-c"}:
            result.append(option)
            continue
        if option not in {"-s","-t","-p","--start-directory","--top-level-directory","--pattern"}:
            return ""
        value=next(options,"")
        pattern=option in {"-p","--pattern"}
        if (not re.fullmatch(r"[\w.*? -]+" if pattern else r"[\w./\\ -]+",value)
                or value.startswith("-") or PureWindowsPath(value).anchor or ".." in PureWindowsPath(value).parts):
            return ""
        result.extend([option, '"'+value+'"' if pattern or " " in value else value])
    return " ".join(result)


def known_check(command):
    if re.search(r"\bunittest\s+discover\b",command,re.I):
        return unittest_command(command)
    # Retain only fixed, non-deploying test commands. Ignore surrounding shell wrappers.
    pattern=r"(?<![\w-])(python(?:\.exe)?\s+-m\s+pytest|pytest|cargo\s+test|go\s+test\s+\./\.\.\.|npm\s+test)(?=\s|$|['\"])"
    m=re.search(pattern,command,re.I)
    return " ".join(m[1].lower().split()).replace("python.exe","python") if m else ""


def observe(task,turn,item):
    if item.get("type")!="commandExecution":
        return
    command=known_check(str(item.get("command","")))
    t=st.get(task)
    if not command or t["kind"] not in {"project","replay"}:
        return
    count=None
    if command.startswith("python -m unittest discover"):
        if item.get("cwd") and Path(item["cwd"]).resolve()!=Path(t["cwd"]).resolve():
            return
        output=item.get("aggregatedOutput") or ""
        totals=re.findall(r"(?m)^Ran (\d+) tests? in [\d.]+s\s*$",output)
        if len(totals)==1:
            skipped=re.search(r"(?m)^OK \([^\n]*\bskipped=(\d+)",output)
            count=max(0,int(totals[0])-int(skipped[1] if skipped else 0))
    init()
    with st.db() as c:
        c.execute("INSERT OR IGNORE INTO checks(task,turn,item,project,command,exit_code,duration_ms,test_count) VALUES(?,?,?,?,?,?,?,?)",
            (task,turn,item["id"],t["source_dir"] or t["cwd"],command,item.get("exitCode"),item.get("durationMs"),count))


def settle():
    for e in st.rows("""SELECT e.*,t.state FROM experiments e JOIN tasks t ON t.id=e.task WHERE
            e.status='testing' AND t.state IN ('completed','failed','cancelled')"""):
        seen=st.rows("SELECT DISTINCT task FROM verified_checks WHERE task IN (?,?) AND command=?",
                     (e["task"],e["candidate"],e["command"]))
        passed=len(seen)==2 and e["state"]=="completed"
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
    ranked=st.rows("""SELECT k.project,k.command,(SELECT v.task FROM verified_checks v
         JOIN tasks src ON src.id=v.task WHERE v.project=k.project AND v.command=k.command
         AND src.kind='project' AND src.state='completed' ORDER BY src.updated DESC,v.item DESC LIMIT 1) candidate,COUNT(*) attempts,
         SUM(CASE WHEN k.exit_code!=0 THEN 1 ELSE 0 END) failures,SUM(k.duration_ms) cost
         FROM checks k JOIN tasks t ON k.task=t.id WHERE t.kind='project' AND t.state='completed'
         GROUP BY k.project,k.command HAVING candidate IS NOT NULL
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

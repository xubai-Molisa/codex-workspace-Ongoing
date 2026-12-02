import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from . import bench, engine, projects, store as st


def emit(x):
    print(json.dumps(x,ensure_ascii=False,indent=2),flush=True)


def main():
    a=argparse.ArgumentParser(prog="python -m workbench")
    subs=a.add_subparsers(dest="cmd",required=True)
    for name in ("serve","guard","reload","wake-check","wake-test","status","start","stop","restart","sessions","web","install","uninstall","quota"):
        subs.add_parser(name)
    for name in ("submit","attach"):
        p=subs.add_parser(name)
        p.add_argument("goal")
        p.add_argument("--cwd",default=str(st.ROOT) if name=="attach" else None)
        if name=="attach":
            p.add_argument("--thread",required=True)
        else:
            p.add_argument("--kind",choices=["project","research"],default="project")
            p.add_argument("--model",default="")
            p.add_argument("--effort",choices=["low","medium","high","xhigh"],default="")
            p.add_argument("--read-only",action="store_true")
    for name in ("pause","resume","cancel","retry"):
        subs.add_parser(name).add_argument("id")
    sub=subs.add_parser("benchmark")
    sub.add_argument("source")
    sub.add_argument("--baseline-only",action="store_true")
    sub.add_argument("--repeat",type=int,default=2)
    subs.add_parser("report").add_argument("suite")
    subs.add_parser("snapshot").add_argument("name")
    sub=subs.add_parser("watch-chat")
    sub.add_argument("--thread",required=True)
    sub.add_argument("--cwd",default=str(st.ROOT))
    sub=subs.add_parser("compare")
    sub.add_argument("manifest")
    sub.add_argument("--left",default="baseline")
    sub.add_argument("--right",default="workbench")
    sub.add_argument("--repeat",type=int,default=2)
    sub=subs.add_parser("link-benefit")
    sub.add_argument("project")
    sub.add_argument("baseline")
    sub=subs.add_parser("record-cost")
    sub.add_argument("label")
    sub.add_argument("tokens",type=int)
    sub.add_argument("--complete",action="store_true")
    sub=subs.add_parser("reset-at")
    sub.add_argument("timestamp",type=float)
    sub=subs.add_parser("research-audit")
    sub.add_argument("brief")
    sub=subs.add_parser("workflow-record")
    sub.add_argument("route")
    sub.add_argument("domain")
    sub.add_argument("lesson")
    sub.add_argument("evidence")
    subs.add_parser("workflow-candidates")
    args=a.parse_args()
    st.init()
    bench.init()
    cmd=args.cmd
    if cmd=="serve":
        from .runtime import serve
        serve()
    elif cmd=="guard":
        from .overnight import guard
        guard()
    elif cmd in {"wake-check","wake-test"}:
        from .overnight import wake_check
        wake_check(test=cmd=="wake-test")
    elif cmd=="reload":
        from .overnight import reload_on_boundary
        reload_on_boundary()
    elif cmd in {"install","uninstall"}:
        subprocess.run(["powershell","-NoProfile","-ExecutionPolicy","RemoteSigned","-File",
            str(st.ROOT/"windows.ps1"),"-Action",cmd,"-Interpreter",sys.executable],check=True)
    elif cmd in {"start","restart","stop"}:
        if cmd in {"restart","stop"}:
            st.configure("service_enabled","0")
            st.configure("stop","1")
        if cmd=="restart":
            for _ in range(120):
                if not st.setting("pid"):break
                time.sleep(.25)
        if cmd in {"start","restart"}:
            st.configure("service_enabled","1")
            st.configure("stop","0")
            subprocess.run(["schtasks","/Run","/TN","CodexEngineeringWorkbench"],check=True)
    elif cmd=="status":
        emit({"pid":st.setting("pid"),"tasks":st.rows("SELECT id,state,kind,thread,wake,error FROM tasks ORDER BY created DESC LIMIT 50")})
    elif cmd=="attach":
        print(engine.attach(args.thread,args.goal,args.cwd))
    elif cmd=="submit":
        print(projects.submit(args.goal,args.cwd,kind=args.kind,model=args.model,effort=args.effort,
                              sandbox="read-only" if args.read_only else "workspace-write"))
    elif cmd=="research-audit":
        from . import research, research_brief
        research.init()
        result=research_brief.audit(Path(args.brief).read_text("utf-8-sig"))
        emit(result)
        if not result["passed"]:
            raise SystemExit(1)
    elif cmd=="workflow-record":
        from . import workflows
        workflows.record(args.route,args.domain,args.lesson,args.evidence)
    elif cmd=="workflow-candidates":
        from . import workflows
        workflows.init()
        emit(st.rows("SELECT * FROM workflow_candidates ORDER BY rowid DESC LIMIT 50"))
    elif cmd in {"pause","resume","cancel","retry"}:
        st.action(args.id,cmd)
    elif cmd=="benchmark":
        print(bench.freeze(args.source,args.baseline_only,args.repeat))
    elif cmd=="report":
        emit(bench.report(args.suite))
    elif cmd=="snapshot":
        bench.save_profile(args.name)
    elif cmd=="watch-chat":
        from .desktop import watch
        print(watch(args.thread,args.cwd))
    elif cmd=="compare":
        print(bench.from_manifest(args.manifest,args.left,args.right,args.repeat))
    elif cmd=="link-benefit":
        bench.compare_project(args.project,args.baseline)
    elif cmd=="record-cost":
        if args.tokens<0: raise ValueError("token 数不能为负")
        with st.db() as c:
            c.execute("INSERT OR REPLACE INTO costs VALUES(?,?,?)",(args.label,args.tokens,int(args.complete)))
    elif cmd=="reset-at":
        st.configure("reset_hint",args.timestamp)
        with st.db() as c:
            c.execute("UPDATE tasks SET wake=? WHERE state='quota_wait'",(args.timestamp,))
    elif cmd=="web":
        from .web import web
        web()
    else:
        with engine.Codex() as s:
            if cmd=="quota":
                engine.quota(s)
                print(st.setting("quota"))
            else:
                emit([{"id":t["id"],"cwd":t["cwd"],"name":t.get("name"),"state":t["status"]}
                    for t in s.call("thread/list",{"limit":30})["data"]])


if __name__=="__main__":
    main()

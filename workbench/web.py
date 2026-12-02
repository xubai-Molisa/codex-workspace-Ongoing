"""Loopback-only UI with a per-process CSRF secret and same-origin writes."""
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sqlite3
import urllib.parse

from . import agenda, bench, capabilities as cap, engine, experience, improve, prepare, projects, research, store as st

PORT=18765
STATIC=Path(__file__).with_name("static")


def snapshot():
    return {"tasks":st.rows("""SELECT id,goal,cwd,kind,state,thread,wake,updated,error FROM tasks
                           ORDER BY created DESC LIMIT 80"""),
            "quota":json.loads(st.setting("quota","{}")),"idle":st.setting("idle_enabled","1")=="1",
            "pending":st.rows("SELECT task,method,request FROM approvals WHERE decision IS NULL"),
            "suites":[r["suite"] for r in st.rows("SELECT DISTINCT suite FROM benchmarks ORDER BY rowid DESC")],
            "root":str(st.ROOT),"pid":st.setting("pid"),"ledger":improve.ledger(),
            "preparation":prepare.overview(),
            "awake":st.setting("guardian_awake"),"guardian_seen":st.setting("guardian_seen"),
            "wake_alarm":st.setting("wake_alarm","0"),"alarm_error":st.setting("wake_alarm_error"),
            "milestones":st.rows("SELECT task,seq,title,done FROM milestones ORDER BY task,seq"),
            "watchers":st.rows("SELECT task,checked,error,failed FROM desktop_watches"),
            "papers":st.rows("SELECT doi,title,year,venue FROM papers ORDER BY checked DESC LIMIT 30"),
            "sources":st.rows("SELECT id,doi,locator,level FROM texts ORDER BY rowid DESC LIMIT 60"),
            "claims":st.rows("SELECT * FROM claims ORDER BY id DESC LIMIT 40"),
            "roots":st.rows("SELECT * FROM roots ORDER BY path")}


def preempt():
    with st.db() as c:
        c.execute("""UPDATE tasks SET intent='preempt' WHERE kind IN ('improve','replay','prepare')
                     AND state IN ('approval','running') AND intent=''""")


def operation(api,d):
    if api=="submit":
        kind="research" if d.get("kind")=="research" else "project"
        task=projects.submit(d["goal"],(d.get("cwd") or "").strip(),kind=kind)
        if d.get("urgent"):
            st.update(task,priority=1)
            preempt()
        return task
    if api=="attach":
        return engine.attach(d["thread"].strip(),d["goal"],d["cwd"])
    if api=="watch":
        from .desktop import watch
        return watch(d["thread"].strip(),d["cwd"])
    if api=="action":
        st.action(d["id"],d["verb"])
    elif api=="idle":
        st.configure("idle_enabled","1" if d["on"] else "0")
        if not d["on"]:
            for t in st.rows("SELECT id FROM tasks WHERE kind IN ('improve','replay','prepare') AND state IN ('running','approval','recovering','queued','retry_wait','quota_wait')"):
                st.configure("idle_paused_"+t["id"],"1")
                st.action(t["id"],"pause")
        else:
            st.configure("scan_after",0)
            for t in st.rows("""SELECT id FROM tasks JOIN settings ON key='idle_paused_'||id AND value='1'
                              WHERE kind IN ('improve','replay','prepare') AND state='paused'"""):
                st.action(t["id"],"resume")
                st.configure("idle_paused_"+t["id"],"0")
    elif api=="permit":
        cap.permit(d["root"],d["kind"])
        st.configure("scan_after",0)
    elif api=="approval":
        if d["decision"] not in ("accept","decline"):raise ValueError("无效的审批决定")
        with st.db() as c:
            if not c.execute("UPDATE approvals SET decision=? WHERE task=? AND decision IS NULL AND request=?",
                             (d["decision"],d["id"],d["request"])).rowcount:
                raise ValueError("审批项已变化，请刷新")
    elif api=="reset":
        when=float(d["wake"])
        st.configure("reset_hint",when)
        with st.db() as c:
            c.execute("UPDATE tasks SET wake=? WHERE state='quota_wait'",(when,))
    elif api=="quota":
        with engine.Codex() as s:engine.quota(s)
    elif api=="paper":
        return research.verify(d["doi"],d.get("title",""))
    elif api=="discover":
        return research.discover(d["query"])
    elif api=="source":
        return research.source(d["doi"],d["locator"],d["level"],d["content"])
    elif api=="claim":
        return research.claim(d["topic"],d["text_id"],d["statement"],d["quote"],d["kind"],d["stance"])
    elif api=="review":
        research.review(int(d["id"]),d["supported"],d["reason"])
    elif api=="version":
        cap.activate(d["name"],d["version"],d["project"])
    else:
        raise ValueError("未知操作")
    return True


def web():
    prepare.init()
    st.init()
    bench.init()
    cap.init()
    agenda.init()
    from .desktop import init as init_desktop_watches
    init_desktop_watches()
    experience.init()
    research.init()
    secret=secrets.token_urlsafe(32)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_):pass
        def reply(self,code,content,mime="application/json"):
            if mime=="application/json":
                content=json.dumps(content,ensure_ascii=False)
            data=content.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type",mime+"; charset=utf-8")
            self.send_header("Content-Length",str(len(data)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Content-Security-Policy","default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(data)
        def trusted_host(self):
            port=self.server.server_port
            return self.headers.get("Host","") in {f"127.0.0.1:{port}",f"localhost:{port}"}
        def do_GET(self):
            if not self.trusted_host():return self.reply(403,{})
            url=urllib.parse.urlsplit(self.path)
            params=dict(urllib.parse.parse_qsl(url.query))
            try:
                if url.path in {"/","/app.js","/style.css"}:
                    filename={"/":"index.html","/app.js":"app.js","/style.css":"style.css"}[url.path]
                    data=(STATIC/filename).read_text("utf-8")
                    self.reply(200,data.replace("__CSRF__",secret),
                               {"index.html":"text/html","app.js":"text/javascript","style.css":"text/css"}[filename])
                elif url.path=="/api/state":self.reply(200,snapshot())
                elif url.path=="/api/task":
                    task=st.get(params["id"])
                    self.reply(200,{"task":task,"events":st.rows("SELECT ts,name,detail FROM events WHERE task=? ORDER BY seq DESC LIMIT 80",(task["id"],)),
                                    "cycles":st.rows("SELECT * FROM quota_cycles WHERE task=? ORDER BY id DESC",(task["id"],)),
                                    "usage":bench.metrics(task["id"])})
                elif url.path=="/api/assets":
                    q="%"+params.get("q","")+"%"
                    self.reply(200,st.rows("SELECT * FROM assets WHERE name LIKE ? OR description LIKE ? ORDER BY active DESC,verified DESC LIMIT 100",(q,q)))
                elif url.path=="/api/report":self.reply(200,bench.report(params["suite"]))
                elif url.path=="/api/evidence":self.reply(200,research.evidence(params["topic"]))
                else:self.reply(404,{})
            except (ValueError,KeyError,sqlite3.Error) as exc:self.reply(400,{"error":str(exc)})
        def do_POST(self):
            if not self.trusted_host() or self.headers.get("Origin")!="http://"+self.headers.get("Host","") or not hmac.compare_digest(
                    self.headers.get("X-Workbench-Token",""),secret):
                return self.reply(403,{"error":"请求来源无效"})
            try:
                size=int(self.headers.get("Content-Length","0"))
                if size<1 or size>1024*1024:raise ValueError("请求大小无效")
                d=json.loads(self.rfile.read(size))
                self.reply(200,operation(self.path.removeprefix("/api/"),d))
            except (ValueError,KeyError,TypeError,OSError,RuntimeError,sqlite3.Error) as exc:
                self.reply(400,{"error":st.clean(exc)[:800]})
    for port in range(PORT,PORT+20):
        try:
            server=ThreadingHTTPServer(("127.0.0.1",port),Handler)
            break
        except OSError:
            continue
    else:
        raise OSError("工作台本地端口均不可用")
    st.configure("url",f"http://127.0.0.1:{server.server_port}/")
    with server:
        server.serve_forever()

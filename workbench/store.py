import contextlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid


ROOT = Path(__file__).resolve().parents[1]
HOME = Path(os.environ.get("WORKBENCH_DATA", ROOT / ".workbench")).resolve()
DB = HOME / "workbench.sqlite3"


def clean(value):
    value = re.sub(r"(?i)(Bearer\s+|(?:api[_-]?key|token|password)\s*[=:]\s*)[^\s,]+",
                   r"\1[redacted]", str(value))
    return re.sub(r"\b(?:sk-|eyJ)[A-Za-z0-9_.-]{15,}", "[redacted]", value)


@contextlib.contextmanager
def db():
    conn = sqlite3.connect(DB, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init():
    HOME.mkdir(parents=True, exist_ok=True)
    with db() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS tasks (
          id TEXT PRIMARY KEY, goal TEXT NOT NULL, cwd TEXT NOT NULL, kind TEXT NOT NULL,
          state TEXT NOT NULL, thread TEXT UNIQUE, turn TEXT, created REAL, updated REAL,
          wake REAL DEFAULT 0, retries INTEGER DEFAULT 0, resumes INTEGER DEFAULT 0,
          checkpoint TEXT DEFAULT '', result TEXT DEFAULT '', error TEXT DEFAULT '',
          model TEXT DEFAULT '', effort TEXT DEFAULT '', branch TEXT DEFAULT '',
          intent TEXT DEFAULT '', previous_thread TEXT DEFAULT '', sandbox TEXT DEFAULT 'workspace-write');
        CREATE TABLE IF NOT EXISTS events (
          seq INTEGER PRIMARY KEY, task TEXT, ts REAL, name TEXT, detail TEXT);
        CREATE TABLE IF NOT EXISTS usage (
          task TEXT, thread TEXT, turn TEXT, tokens INTEGER, duration REAL DEFAULT 0,
          PRIMARY KEY(task,thread,turn));
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS approvals (task TEXT PRIMARY KEY, method TEXT, request TEXT, decision TEXT);
        CREATE TABLE IF NOT EXISTS quota_cycles(id INTEGER PRIMARY KEY,task TEXT,blocked REAL,
          expected REAL,available REAL,started REAL,old_thread TEXT,new_thread TEXT,reason TEXT);
        CREATE UNIQUE INDEX IF NOT EXISTS quota_open ON quota_cycles(task) WHERE started IS NULL;
        CREATE TABLE IF NOT EXISTS chat_cleanup(
          thread TEXT PRIMARY KEY, outcome TEXT NOT NULL, next_try REAL NOT NULL DEFAULT 0,
          attempts INTEGER NOT NULL DEFAULT 0, detail TEXT DEFAULT '');
        """)
        cols={row[1] for row in c.execute("PRAGMA table_info(tasks)")}
        if "source_dir" not in cols:
            c.execute("ALTER TABLE tasks ADD COLUMN source_dir TEXT DEFAULT ''")
        if "attached" not in cols:
            c.execute("ALTER TABLE tasks ADD COLUMN attached INTEGER DEFAULT 0")
        if "priority" not in cols:
            c.execute("ALTER TABLE tasks ADD COLUMN priority INTEGER DEFAULT 0")


def setting(key, default=""):
    with db() as c:
        row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def configure(key, value):
    with db() as c:
        c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, str(value)))


def log(c, task, name, detail=""):
    c.execute("INSERT INTO events(task,ts,name,detail) VALUES(?,?,?,?)",
              (task, time.time(), name, clean(detail)[:6000]))


def rows(query, args=()):
    with db() as c:
        return [dict(r) for r in c.execute(query, args)]


def get(task):
    found = rows("SELECT * FROM tasks WHERE id=?", (task,))
    if not found:
        raise ValueError("任务不存在")
    return found[0]


def create(goal, cwd, *, thread=None, kind="project", checkpoint="", model="", effort="",
           sandbox="workspace-write", branch="", connection=None):
    cwd = Path(cwd).resolve(strict=True)
    if not cwd.is_dir() or not goal.strip():
        raise ValueError("请提供有效的项目目录和目标")
    task = uuid.uuid4().hex[:16]
    now = time.time()
    with (db() if connection is None else contextlib.nullcontext(connection)) as c:
        c.execute("""INSERT INTO tasks(id,goal,cwd,kind,state,thread,created,updated,
                  checkpoint,model,effort,sandbox,branch) VALUES(?,?,?,?,'queued',?,?,?,?,?,?,?,?)""",
                  (task, goal.strip(), str(cwd), kind, thread, now, now, checkpoint,
                   model, effort, sandbox, branch))
        log(c, task, "queued")
    return task


def update(task, state=None, **fields):
    if state:
        fields["state"] = state
    fields["updated"] = time.time()
    with db() as c:
        c.execute("UPDATE tasks SET " + ",".join(f"{key}=?" for key in fields) +
                  " WHERE id=?", (*fields.values(), task))
        if state:
            log(c, task, state, fields.get("error", ""))


def worker_update(task,state,**fields):
    """A slow quota or RPC reply cannot undo a user's concurrent stop/pause."""
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        current=c.execute("SELECT state,intent FROM tasks WHERE id=?",(task,)).fetchone()
        if current["state"] in {"paused","cancelled","completed"}:
            return
        if current["intent"] in {"pause","cancel"}:
            state="paused" if current["intent"]=="pause" else "cancelled"
            fields.update(intent="",wake=0)
        fields.update(state=state,updated=time.time())
        c.execute("UPDATE tasks SET "+",".join(f"{k}=?" for k in fields)+" WHERE id=?",(*fields.values(),task))
        log(c,task,state,fields.get("error",""))


def action(task, verb):
    if verb not in {"pause", "resume", "cancel", "retry"}:
        raise ValueError("未知操作")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        t=c.execute("SELECT state FROM tasks WHERE id=?",(task,)).fetchone()
        if not t or t[0] in {"completed","cancelled"}:
            raise ValueError("任务已结束或不存在")
        if verb in {"resume","retry"} and t[0] not in {"paused","needs_user","failed","retry_wait","quota_wait"}:
            raise ValueError("当前任务无需恢复")
        if t[0] in {"running","approval"}:
            c.execute("UPDATE tasks SET intent=?,updated=? WHERE id=?",(verb,time.time(),task))
        else:
            state={"pause":"paused","cancel":"cancelled","resume":"queued","retry":"queued"}[verb]
            c.execute("UPDATE tasks SET state=?,intent='',wake=0,retries=0,updated=? WHERE id=?",(state,time.time(),task))
            log(c,task,state)


def note(task, name, detail):
    with db() as c:
        log(c, task, name, detail)


def json_setting(key, value):
    configure(key, json.dumps(value, ensure_ascii=False))

"""Archive finished workbench-owned auxiliary chats and remember the decision across restarts."""
import logging
from pathlib import Path
import time

from . import desktop, store as st
from .rpc import Codex


GRACE = 600
KINDS = ("acceptance", "bench_baseline", "bench_workbench", "improve", "replay", "prepare")


def candidates(now, limit):
    placeholders = ",".join("?" for _ in KINDS)
    return st.rows(f"""SELECT t.*, COALESCE(c.attempts,0) AS attempts
        FROM tasks t LEFT JOIN chat_cleanup c ON t.thread=c.thread
        WHERE t.kind IN ({placeholders}) AND t.attached=0 AND t.state='completed'
        AND t.turn IS NOT NULL AND t.thread IS NOT NULL AND t.updated<=?
        AND (t.kind!='acceptance' OR t.resumes>=1)
        AND (c.thread IS NULL OR (c.outcome='retry' AND c.next_try<=?))
        ORDER BY t.updated LIMIT ?""", (*KINDS, now-GRACE, now, limit))


def archive_finished(server, thread, turn):
    info = server.call("thread/read", {"threadId": thread})["thread"]
    if info["id"] != thread:
        raise ValueError("读取的会话 ID 与任务不符")
    if info.get("section"):
        return "kept", "聊天已分组"
    if Path(info.get("path") or "").parent.name == "archived_sessions":
        return "archived", "会话已经归档"
    latest = desktop.latest(server, thread)
    if latest.get("id") and latest["id"] != turn:
        return "kept", "聊天已有其他轮次"
    if (info["status"]["type"] not in {"idle", "notLoaded"} or
            latest.get("id") != turn or latest.get("status") != "completed"):
        return "retry", "等待聊天结束"
    server.call("thread/archive", {"threadId": thread})
    return "archived", "已归档运行聊天"


def record(task, outcome, detail, now):
    attempts = task["attempts"] + 1
    retry = now + min(3600, 60 * 2 ** min(attempts-1, 6)) if outcome == "retry" else 0
    with st.db() as c:
        c.execute("""INSERT OR REPLACE INTO chat_cleanup(thread,outcome,next_try,attempts,detail)
                     VALUES(?,?,?,?,?)""", (task["thread"], outcome, retry, attempts, st.clean(detail)[:500]))
        if outcome != "retry":
            st.log(c, task["id"], "chat_"+outcome, detail)


def sweep(server_factory=Codex, *, now=None, limit=12):
    now = time.time() if now is None else now
    pending = candidates(now, limit)
    if not pending:
        return
    with server_factory() as server:
        for task in pending:
            current = st.get(task["id"])
            if (current["state"] != "completed" or current["attached"] or
                    current["thread"] != task["thread"] or current["turn"] != task["turn"]):
                continue
            try:
                outcome, detail = archive_finished(server, task["thread"], task["turn"])
            except (OSError, RuntimeError, TimeoutError, ValueError, KeyError) as exc:
                outcome, detail = "retry", str(exc)
            record(task, outcome, detail, now)


def maintain():
    while True:
        try:
            sweep()
        except Exception:
            logging.exception("运行聊天归档检查失败")
        time.sleep(60)

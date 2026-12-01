import contextlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import chat_cleanup, store


class Server:
    def __init__(self):
        self.tip = {"id": "turn", "status": "completed"}
        self.status = "notLoaded"
        self.section = None
        self.archived = set()
        self.calls = []
        self.lose_reply = False

    def call(self, method, params):
        thread = params["threadId"]
        self.calls.append((method, thread))
        if method == "thread/read":
            folder = "archived_sessions" if thread in self.archived else "sessions"
            return {"thread": {"id": thread, "status": {"type": self.status},
                               "section": self.section, "path": str(Path(folder)/"chat.jsonl")}}
        if method == "thread/turns/list":
            return {"data": [self.tip]}
        if method == "thread/archive":
            self.archived.add(thread)
            if self.lose_reply:
                raise TimeoutError("archive response")
            return {}
        raise AssertionError(method)


class ChatCleanupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "HOME", self.root))
        self.enterContext(patch.object(store, "DB", self.root/"database"))
        store.init()
        self.server = Server()
        self.now = 5000

    def task(self, thread, kind="improve", state="completed", **fields):
        task = store.create("test", self.root, kind=kind, thread=thread)
        store.update(task, state, turn="turn", **fields)
        with store.db() as c:
            c.execute("UPDATE tasks SET updated=? WHERE id=?", (self.now-chat_cleanup.GRACE, task))
        return task

    def sweep(self, seconds=0):
        chat_cleanup.sweep(lambda: contextlib.nullcontext(self.server), now=self.now+seconds)

    def test_only_terminal_owned_auxiliary_chats_after_grace(self):
        for kind in ("project", "research", "desktop"):
            self.task(kind, kind)
        self.task("attached", attached=1)
        for state in ("running", "paused", "quota_wait", "needs_user", "cancelled"):
            self.task(state, state=state)
        for kind in chat_cleanup.KINDS:
            self.task(kind+"-finished", kind, resumes=1)
        self.task("test-between-turns", "acceptance")
        self.sweep(-1)
        self.assertFalse(self.server.calls)
        self.sweep()
        self.assertEqual(self.server.archived, {kind+"-finished" for kind in chat_cleanup.KINDS})
        self.server.archived.clear()  # The user restored these chats.
        self.server.calls.clear()
        self.sweep(86400)
        self.assertFalse(self.server.calls)

    def test_user_continuation_or_section_keeps_the_chat(self):
        self.task("continued")
        self.server.tip["id"] = "users-new-turn"
        self.sweep()
        self.task("organized")
        self.server.section = {"id": "project-notes"}
        self.sweep()
        self.assertFalse(self.server.archived)
        self.assertEqual(store.rows("SELECT DISTINCT outcome FROM chat_cleanup"), [{"outcome": "kept"}])

    def test_busy_status_and_lost_archive_acknowledgement(self):
        self.task("busy")
        self.server.status = "active"
        self.sweep()
        self.server.status = "idle"
        self.sweep(59)
        self.assertFalse(self.server.archived)
        self.server.lose_reply = True
        self.sweep(60)
        self.assertEqual(self.server.archived, {"busy"})
        self.sweep(180)
        self.assertEqual(self.server.calls.count(("thread/archive", "busy")), 1)
        self.assertEqual(store.rows("SELECT outcome FROM chat_cleanup")[0]["outcome"], "archived")

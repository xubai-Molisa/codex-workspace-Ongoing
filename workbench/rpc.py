"""One private stdio connection to the installed Codex App Server."""
import json
import os
import queue
import shutil
import subprocess
import threading
import time
from collections import deque


class ProtocolError(RuntimeError):
    def __init__(self, error):
        self.detail = error
        super().__init__(str(error.get("message", error))[:1200])


class Codex:
    def __init__(self, command=None):
        command = command or [shutil.which("codex") or "codex", "app-server", "--listen", "stdio://"]
        env = {k: v for k, v in os.environ.items() if k not in {
            "CODEX_THREAD_ID", "CODEX_SESSION_ID", "CODEX_TOOL_CALL_ID", "CODEX_APP_TOOLS_PIPE_PATH"}}
        self.child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                      errors="replace", env=env,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.inbox = queue.Queue()
        self.pending = deque()
        self.seq = 0
        threading.Thread(target=self._read, daemon=True).start()
        try:
            self.call("initialize", {"clientInfo": {"name": "engineering_workbench",
                      "title": "Engineering Workbench", "version": "1.0"}})
            self.send({"method": "initialized"})
        except BaseException:
            self.close()
            raise

    def _read(self):
        try:
            for line in self.child.stdout:
                try:
                    self.inbox.put(json.loads(line))
                except ValueError:
                    continue
        finally:
            self.inbox.put(None)

    def send(self, packet):
        self.child.stdin.write(json.dumps(packet, ensure_ascii=False) + "\n")
        self.child.stdin.flush()

    def _next(self, timeout):
        packet = self.inbox.get(timeout=timeout)
        if packet is None:
            raise ConnectionError("Codex App Server 已退出")
        return packet

    def event(self, timeout=1):
        return self.pending.popleft() if self.pending else self._next(timeout)

    def call(self, method, params=None, timeout=40):
        self.seq += 1
        ident = self.seq
        self.send({"id": ident, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            try:
                msg = self._next(max(0, deadline - time.monotonic()))
            except queue.Empty as exc:
                raise TimeoutError(method) from exc
            if "method" in msg or msg.get("id") != ident:
                self.pending.append(msg)
                continue
            if "error" in msg:
                raise ProtocolError(msg["error"])
            return msg["result"]

    def close(self):
        try:
            self.child.stdin.close()
        except OSError:
            pass
        try:
            self.child.wait(5)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.wait()
        self.child.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

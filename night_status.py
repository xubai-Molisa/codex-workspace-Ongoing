"""Inspect one local workbench without starting a worker or contacting Codex."""
import argparse
from contextlib import closing, contextmanager
import ctypes
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import time


def pid_status(value):
    if not value:
        return "未登记"
    try:
        pid = int(value)
        if not 0 < pid < 2**32:
            raise ValueError
    except (TypeError, ValueError):
        return "无效 PID"

    if os.name == "nt":
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE only
        if not handle:
            error = ctypes.get_last_error()
            return "已退出" if error == 87 else f"无法核实（WinError {error}）"
        try:
            status = kernel.WaitForSingleObject(handle, 0)
            if status == 258:  # WAIT_TIMEOUT: process is still running
                return "存活"
            if status == 0:  # signaled process handle
                return "已退出"
            return f"无法核实（WinError {ctypes.get_last_error()}）"
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return "已退出"
    except (OSError, OverflowError) as exc:
        return f"无法核实（{exc}）"
    return "存活"


def file_version(path, header_size):
    # Include the WAL generation header even on systems with deferred mtimes.
    with path.open("rb") as stream:
        stat = os.fstat(stream.fileno())
        return stat.st_ino, stat.st_size, stat.st_mtime_ns, stream.read(header_size)


def source_version(database, wal):
    main = file_version(database, 100)
    # An active/hot rollback journal can contain the only committed version
    # of a page. The workbench normally uses WAL.
    journal = database.with_name(database.name + "-journal")
    try:
        if journal.stat().st_size:
            raise OSError("检测到回滚日志，请在事务结束后重新巡检")
    except FileNotFoundError:
        pass
    try:
        return main, file_version(wal, 32)
    except FileNotFoundError:
        return main, None


@contextmanager
def open_snapshot(database):
    # Even mode=ro can create -wal/-shm beside a closed WAL database.
    # Stage the main file and committed WAL in private scratch space. SQLite
    # reconstructs its shared-memory index there, never in the status folder.
    wal = database.with_name(database.name + "-wal")
    version = source_version(database, wal)
    with tempfile.TemporaryDirectory(prefix="night-status-") as scratch:
        copy = Path(scratch).resolve() / database.name
        copy_wal = copy.with_name(wal.name)
        for attempt in range(3):
            if attempt:
                version = source_version(database, wal)
            shutil.copyfile(database, copy)
            if version[1] is not None:
                try:
                    shutil.copyfile(wal, copy_wal)
                except FileNotFoundError:
                    continue  # a writer checkpointed and removed its WAL
            else:
                copy_wal.unlink(missing_ok=True)
            if version == source_version(database, wal):
                break
        else:
            raise OSError("复制期间状态库持续变化，请重新巡检")
        with closing(sqlite3.connect(copy.as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            yield conn


def local_time(timestamp):
    try:
        return datetime.fromtimestamp(timestamp).astimezone().isoformat(
            sep=" ", timespec="seconds")
    except (TypeError, ValueError, OSError, OverflowError):
        return "时间未知"


def wake_time(wake, now):
    if wake == 0:
        return "已可调度"
    stamp = local_time(wake)
    if stamp != "时间未知" and wake <= now:
        return stamp + "（已到期）"
    return stamp


def quota_lines(raw, waiting, alive, now, next_probe=None):
    try:
        snapshot = json.loads(raw)
    except (ValueError, TypeError):
        snapshot = None
    if not isinstance(snapshot, dict):
        snapshot = {}
    observed = snapshot.get("at")
    lines = []
    if observed:
        lines.append(f"上次额度快照  {local_time(observed)}")
    windows = snapshot.get("windows")
    if not isinstance(windows, list):
        windows = []
    for window in windows:
        if not isinstance(window, dict):
            continue
        used = window.get("usedPercent")
        if isinstance(used, (float, int)) and used >= 100:
            minutes = window.get("windowDurationMins")
            label = "时长未知的窗口"
            if isinstance(minutes, (int, float)):
                label = {300: "五小时窗口", 10080: "周窗口"}.get(minutes, f"{minutes} 分钟窗口")
            lines.append(f"快照中已用尽  {label}，重置时间 {local_time(window.get('resetsAt') or None)}")

    if not waiting:
        probe = "无额度等待任务"
    elif alive != "存活":
        probe = "无法预计（无已确认存活的监督 PID）"
    elif next_probe:
        try:
            probe = f"调度器登记的复查时间 {wake_time(float(next_probe), now)}"
        except ValueError:
            probe = "调度时间无效"
    elif isinstance(observed, (int, float)) and observed > 0:
        probe = f"空闲探测参考 {wake_time(observed + 60, now)}（上次快照加 60 秒，精确时刻未入库）"
    else:
        probe = "精确时刻未知（空闲时约每 60 秒探测）"
    lines.append(f"下次额度复查  {probe}")
    return lines


WAIT_REASONS = {
    "quota_wait": "额度耗尽", "retry_wait": "网络重试", "recovering": "恢复核对",
    "approval": "等待审批", "needs_user": "需要人工处理", "paused": "已暂停",
}


def report(database):
    with open_snapshot(database) as conn:
        settings = dict(conn.execute("""SELECT key,value FROM settings WHERE key IN
                                    ('pid','quota','next_quota_probe','guardian_awake','guardian_seen')"""))
        placeholders = ",".join("?" for _ in WAIT_REASONS)
        waits = conn.execute(f"""SELECT id,kind,state,error,wake FROM tasks
            WHERE state IN ({placeholders}) ORDER BY wake,updated DESC,id""", tuple(WAIT_REASONS)).fetchall()
        latest = conn.execute("""SELECT id,kind,goal,state,updated,checkpoint,result,error FROM tasks
            WHERE kind IN ('project','research') ORDER BY updated DESC,id LIMIT 1""").fetchone()

    now = time.time()
    pid = settings.get("pid")
    alive = pid_status(pid)
    lines = [f"监督程序 PID  {pid or '—'}  {alive}", "等待原因"]
    for task in waits:
        state = task["state"]
        line = f"  {task['id']} [{task['kind']}/{state}] {WAIT_REASONS[state]}"
        if task["error"]:
            line += f" · {task['error']}"
        if state in ("quota_wait", "retry_wait", "recovering"):
            line += f" · 任务唤醒 {wake_time(task['wake'], now)}"
        lines.append(line)
    if not waits:
        lines.append("  无等待任务")
    quota_waits = [task for task in waits if task["state"] == "quota_wait"]
    lines.extend(quota_lines(settings.get("quota"),quota_waits,alive,now,settings.get("next_quota_probe")))
    if settings.get("guardian_seen"):
        lines.append(f"守护进程最近心跳  {local_time(float(settings['guardian_seen']))}，"
                     f"防空闲睡眠请求 {settings.get('guardian_awake','未知')}")
    if quota_waits:
        lines.append(f"最早额度任务唤醒  {wake_time(quota_waits[0]['wake'], now)}")
    lines.append("最近的正式任务进度")
    if latest:
        lines.extend([f"  {latest['id']} [{latest['kind']}/{latest['state']}] {latest['goal']}",
                      f"  更新时间  {local_time(latest['updated'])}",
                      f"  检查点  {latest['checkpoint'] or '尚无记录'}"])
        if latest["result"]:
            lines.append(f"  结果  {latest['result']}")
        if latest["error"] and latest["state"] == "failed":
            lines.append(f"  错误  {latest['error']}")
    else:
        lines.append("  暂无正式任务")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="只读查看工作台夜间状态")
    parser.add_argument("--data", required=True, type=Path, help="含 workbench.sqlite3 的状态目录")
    database = parser.parse_args().data / "workbench.sqlite3"
    try:
        print(report(database))
    except FileNotFoundError:
        print(f"找不到状态数据库 {database}", file=sys.stderr)
        return 1
    except (sqlite3.Error, OSError) as exc:
        print(f"无法读取状态数据库 {database}（{exc}）", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

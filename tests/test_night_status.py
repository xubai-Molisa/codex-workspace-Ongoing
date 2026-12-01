from contextlib import closing
from datetime import datetime
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import night_status
from workbench import store


ROOT = Path(__file__).resolve().parents[1]


class NightStatusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=ROOT)))
        self.data = self.tmp / "夜班 #100%"
        self.db = self.data / "workbench.sqlite3"
        self.enterContext(patch.object(store, "HOME", self.data))
        self.enterContext(patch.object(store, "DB", self.db))

    def cli(self):
        env = dict(os.environ, TMPDIR=str(self.tmp), TEMP=str(self.tmp), TMP=str(self.tmp))
        return subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(ROOT / "night_status.py"),
             "--data", str(self.data)], cwd=ROOT, env=env, capture_output=True,
            encoding="utf-8", timeout=15)

    def source_files(self):
        # Windows byte-range locks protect parts of the active shared-memory index.
        return {p.name: (p.stat().st_mtime_ns, p.stat().st_size,
                         None if p.name.endswith("-shm") else p.read_bytes())
                for p in self.data.iterdir()}

    def test_missing_database_and_directory_stay_missing(self):
        for existing_dir in (False, True):
            with self.subTest(existing_dir=existing_dir):
                if existing_dir:
                    self.data.mkdir()
                run = self.cli()
                self.assertEqual(run.returncode, 1)
                self.assertIn("找不到状态数据库", run.stderr)
                self.assertEqual(self.data.exists(), existing_dir)
                self.assertFalse(self.db.exists())

    def test_cold_wal_database_is_unchanged_and_connection_is_read_only(self):
        store.init()
        before = self.source_files()
        run = self.cli()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("未登记", run.stdout)
        self.assertIn("无额度等待任务", run.stdout)
        self.assertIn("暂无正式任务", run.stdout)
        with night_status.open_snapshot(self.db) as conn:
            with self.assertRaises(sqlite3.OperationalError) as failure:
                conn.execute("INSERT INTO settings VALUES('stop','1')")
            self.assertEqual(failure.exception.sqlite_errorcode, sqlite3.SQLITE_READONLY)
        self.assertEqual(before, self.source_files())

    def test_live_wal_exposes_only_committed_progress(self):
        store.init()
        task = store.create("核对恢复产物", self.data)
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute("UPDATE tasks SET checkpoint='已核对文件' WHERE id=?", (task,))
            writer.commit()
            writer.execute("UPDATE tasks SET checkpoint='未提交的进度' WHERE id=?", (task,))
            self.assertGreater(Path(str(self.db) + "-wal").stat().st_size, 32)
            before = self.source_files()
            run = self.cli()
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("已核对文件", run.stdout)
            self.assertNotIn("未提交的进度", run.stdout)
            self.assertEqual(before, self.source_files())

    def test_retries_if_a_commit_lands_during_copy(self):
        store.init()
        task = store.create("快照一致性", self.data, checkpoint="旧检查点")
        copyfile = night_status.shutil.copyfile
        with closing(sqlite3.connect(self.db)) as writer:
            main_copies = []

            def concurrent_commit(source, destination):
                result = copyfile(source, destination)
                if source == self.db:
                    main_copies.append(destination)
                    if len(main_copies) == 1:
                        writer.execute("UPDATE tasks SET checkpoint='新检查点' WHERE id=?", (task,))
                        writer.commit()
                return result

            with patch.object(night_status.shutil, "copyfile", side_effect=concurrent_commit):
                status = night_status.report(self.db)
            self.assertEqual(len(main_copies), 2)
            self.assertIn("新检查点", status)
            self.assertNotIn("旧检查点", status)

    def test_five_hour_and_weekly_quota(self):
        store.init()
        store.configure("pid", os.getpid())
        task = store.create("交付工程", self.data)
        other = store.create("后台改进", self.data, kind="improve")
        now = int(time.time())
        short = now + 5 * 3600
        week = now + 7 * 86400

        def stamp(ts):
            return datetime.fromtimestamp(ts).astimezone().isoformat(sep=" ", timespec="seconds")

        for short_used, week_used, wake in [(100, 20, short), (30, 100, week), (100, 100, week)]:
            with self.subTest(short_used=short_used, week_used=week_used):
                store.json_setting("quota", {"at": now, "windows": [
                    {"usedPercent": short_used, "windowDurationMins": 300, "resetsAt": short},
                    {"usedPercent": week_used, "windowDurationMins": 10080, "resetsAt": week}]})
                store.update(task, "quota_wait", wake=wake, error="官方账户窗口已用尽",
                             checkpoint="已通过第一阶段")
                store.update(other, "completed", checkpoint="后台检查点")
                run = self.cli()
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIn(f"{os.getpid()}  存活", run.stdout)
                self.assertIn(f"{task} [project/quota_wait] 额度耗尽 · 官方账户窗口已用尽", run.stdout)
                self.assertEqual("五小时窗口" in run.stdout, short_used == 100)
                self.assertEqual("周窗口" in run.stdout, week_used == 100)
                self.assertIn(f"下次额度复查  空闲探测参考 {stamp(now + 60)}", run.stdout)
                self.assertIn(f"最早额度任务唤醒  {stamp(wake)}", run.stdout)
                self.assertIn("已通过第一阶段", run.stdout)
                self.assertNotIn("后台检查点", run.stdout)

    def test_exited_pid_and_due_wake(self):
        store.init()
        task = store.create("恢复会话", self.data)
        store.update(task, "quota_wait", wake=0)
        with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"],
                              stdin=subprocess.PIPE) as child:
            store.configure("pid", child.pid)
            self.assertIn(f"{child.pid}  存活", night_status.report(self.db))
            child.communicate(timeout=10)
            status = night_status.report(self.db)
            self.assertIn(f"{child.pid}  已退出", status)
            self.assertIn("下次额度复查  无法预计", status)
            self.assertIn("最早额度任务唤醒  已可调度", status)

    def test_non_quota_waits_and_latest_formal_progress(self):
        store.init()
        project = store.create("工程", self.data)
        study = store.create("研究", self.data, kind="research")
        store.update(project, "retry_wait", wake=time.time() - 60, error="连接超时")
        store.update(study, "needs_user", checkpoint="已核对原文", result="等待输入", error="请确认材料")
        with store.db() as conn:
            conn.execute("UPDATE tasks SET updated=1 WHERE id=?", (project,))
        store.create("评测", self.data, kind="bench_workbench")
        status = night_status.report(self.db)
        self.assertIn("网络重试 · 连接超时", status)
        self.assertIn("已到期", status)
        self.assertIn("需要人工处理 · 请确认材料", status)
        self.assertIn("无额度等待任务", status)
        self.assertIn(f"{study} [research/needs_user] 研究", status)
        self.assertIn("已核对原文", status)
        self.assertIn("结果  等待输入", status)
        self.assertNotIn("评测", status)

    def test_invalid_pid_and_missing_quota_snapshot(self):
        store.init()
        task = store.create("等待额度", self.data)
        store.update(task, "quota_wait", wake=time.time() + 120)
        store.configure("pid", "-1")
        self.assertIn("无效 PID", night_status.report(self.db))
        store.configure("pid", os.getpid())
        store.configure("quota", "partial JSON")
        self.assertIn("下次额度复查  精确时刻未知", night_status.report(self.db))


if __name__ == "__main__":
    unittest.main()

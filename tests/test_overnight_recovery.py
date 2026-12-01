from contextlib import nullcontext
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from workbench import engine, store


START = 1_800_000_000
FIVE_HOURS = START + 5 * 3600
ONE_WEEK = START + 7 * 86400


def quota_reply(short_used, week_used):
    return {"rateLimitsByLimitId": {"codex": {
        "limitId": "codex",
        "primary": {"windowDurationMins": 300, "usedPercent": short_used, "resetsAt": FIVE_HOURS},
        "secondary": {"windowDurationMins": 10080, "usedPercent": week_used, "resetsAt": ONE_WEEK},
    }}}


class OvernightRecoveryTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=store.ROOT)))
        self.enterContext(patch.object(store, "HOME", root))
        self.enterContext(patch.object(store, "DB", root / "workbench.sqlite3"))
        self.clock = self.enterContext(patch.object(engine.time, "time", return_value=START))
        store.init()
        self.task = store.create("继续核对产物", root, thread="original-thread", checkpoint="第一步完成")
        self.server = Mock(spec_set=["call", "event"])

    def run_task(self):
        engine.run(self.task, server_factory=lambda: nullcontext(self.server))

    def block_at_start(self, short_used, week_used, expected_wake):
        self.server.call.side_effect = [quota_reply(short_used, week_used)]
        self.run_task()
        self.server.call.assert_called_once_with("account/rateLimits/read", timeout=20)
        task = store.get(self.task)
        self.assertEqual((task["state"], task["wake"]), ("quota_wait", expected_wake))
        self.server.call.reset_mock()

    def test_early_refresh_resumes_original_thread_before_reset(self):
        # Exercise an in-turn limit, whose error text differs from a preflight wait.
        store.update(self.task, "running", turn="interrupted-turn")
        self.server.call.side_effect = [quota_reply(100, 20)]
        engine.defer(self.task, "usage limit reached", "quota", self.server)
        self.assertEqual(store.get(self.task)["wake"], FIVE_HOURS)
        self.clock.return_value = START + 60

        available = quota_reply(15, 20)
        self.server.call.side_effect = [available]
        self.assertEqual(engine.quota(self.server), (False, 0))
        task = store.get(self.task)
        self.assertEqual((task["state"], task["wake"], task["resumes"]), ("quota_wait", 0, 0))
        self.assertEqual(task["checkpoint"], "第一步完成")

        self.server.call.reset_mock()
        self.server.call.side_effect = [
            available, {"thread": {"status": {"type": "idle"}}}, {}, {"turn": {"id": "next-turn"}}]
        result = {"status": "completed", "checkpoint": "第二步完成", "result": "已核对"}
        self.server.event.side_effect = [{"method": "turn/completed", "params": {"turn": {
            "id": "next-turn", "status": "completed",
            "items": [{"type": "agentMessage", "text": json.dumps(result)}]}}}]
        self.run_task()
        calls = [call.args for call in self.server.call.call_args_list]
        self.assertEqual([args[0] for args in calls],
                         ["account/rateLimits/read", "thread/read", "thread/resume", "turn/start"])
        self.assertEqual(calls[2][1]["threadId"], "original-thread")
        self.assertEqual(calls[3][1]["threadId"], "original-thread")
        self.assertIn("第一步完成", calls[3][1]["input"][0]["text"])
        task = store.get(self.task)
        self.assertEqual((task["state"], task["resumes"], task["result"]), ("completed", 1, "已核对"))

    def test_week_still_blocks_after_five_hour_window_recovers(self):
        self.block_at_start(100, 100, ONE_WEEK)
        self.clock.return_value = FIVE_HOURS + 1
        self.server.call.side_effect = [quota_reply(0, 100)]
        self.assertEqual(engine.quota(self.server), (True, ONE_WEEK))
        self.assertEqual(store.get(self.task)["wake"], ONE_WEEK)
        engine.run(self.task, server_factory=lambda: self.fail("周窗口耗尽时不应进入执行"))
        task = store.get(self.task)
        self.assertEqual((task["state"], task["resumes"]), ("quota_wait", 0))

    def test_due_task_rechecks_week_before_resuming(self):
        self.block_at_start(100, 95, FIVE_HOURS)
        self.clock.return_value = FIVE_HOURS
        self.server.call.side_effect = [quota_reply(0, 100)]
        self.run_task()
        self.server.call.assert_called_once_with("account/rateLimits/read", timeout=20)
        task = store.get(self.task)
        self.assertEqual((task["state"], task["wake"], task["resumes"]), ("quota_wait", ONE_WEEK, 0))

    def test_paused_task_stays_paused_on_early_refresh(self):
        self.block_at_start(100, 20, FIVE_HOURS)
        store.action(self.task, "pause")
        paused = store.get(self.task)
        self.assertEqual(paused["state"], "paused")
        self.clock.return_value = START + 60
        self.server.call.side_effect = [quota_reply(0, 20)]
        self.assertEqual(engine.quota(self.server), (False, 0))
        engine.run(self.task, server_factory=lambda: self.fail("暂停任务不应进入执行"))
        self.assertEqual(store.get(self.task), paused)

    def test_pause_while_due_quota_read_is_in_flight(self):
        self.block_at_start(100, 20, FIVE_HOURS)
        self.clock.return_value = FIVE_HOURS

        def pause_before_reply(method, **kwargs):
            self.assertEqual(method, "account/rateLimits/read")
            store.action(self.task, "pause")
            return quota_reply(0, 100)

        self.server.call.side_effect = pause_before_reply
        self.run_task()
        task = store.get(self.task)
        self.assertEqual((task["state"], task["wake"]), ("paused", 0))
        self.clock.return_value += 60
        self.server.call.side_effect = [quota_reply(0, 10)]
        engine.quota(self.server)
        engine.run(self.task, server_factory=lambda: self.fail("额度恢复后仍应保持暂停"))
        self.assertEqual(store.get(self.task), task)

    def test_pause_during_successful_preflight_prevents_thread_resume(self):
        def pause_before_reply(method, *args, **kwargs):
            self.assertEqual(method, "account/rateLimits/read")
            store.action(self.task, "pause")
            return quota_reply(0, 20)

        self.server.call.side_effect = pause_before_reply
        self.run_task()
        self.server.call.assert_called_once_with("account/rateLimits/read", timeout=20)
        task = store.get(self.task)
        self.assertEqual((task["state"], task["resumes"]), ("paused", 0))

    def test_failed_quota_read_cannot_schedule_a_paused_task_for_retry(self):
        def disconnect_after_pause(method, **kwargs):
            store.action(self.task, "pause")
            raise ConnectionError("fixture disconnected")

        self.server.call.side_effect = disconnect_after_pause
        self.run_task()
        task = store.get(self.task)
        self.assertEqual((task["state"], task["wake"], task["retries"]), ("paused", 0, 0))

    def test_pause_intent_during_in_turn_quota_read(self):
        store.update(self.task, "running", turn="interrupted-turn")

        def pause_before_reply(method, **kwargs):
            store.action(self.task, "pause")
            return quota_reply(100, 100)

        self.server.call.side_effect = pause_before_reply
        engine.defer(self.task, "usage limit reached", "quota", self.server)
        task = store.get(self.task)
        self.assertEqual((task["state"], task["intent"], task["wake"]), ("paused", "", 0))


if __name__ == "__main__":
    unittest.main()

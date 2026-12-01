from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import capabilities, experience, store


class DiscoveryCommandTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.project = root/"project"
        self.project.mkdir()
        self.enterContext(patch.object(store, "HOME", root/"data"))
        self.enterContext(patch.object(store, "DB", root/"data"/"db"))
        store.init()
        capabilities.init()
        self.command = "python -m unittest discover -s Tests"

    def observed(self, task, output, event="run"):
        experience.observe(task, "turn", dict(type="commandExecution", id=event, command=self.command,
                           aggregatedOutput=output, exitCode=0, cwd=store.get(task)["cwd"]))

    def test_wrapped_command_paths_patterns_and_unrelated_shell_text(self):
        wrapped = """powershell.exe -NoProfile -Command "python -m unittest discover -s Tests -p 'test_*.py'" """
        self.assertEqual(experience.known_check(wrapped), self.command+' -p "test_*.py"')
        self.assertEqual(experience.known_check(r'python -m unittest discover -s Tests\Unit'),
                         r'python -m unittest discover -s Tests\Unit')
        for cmd in ['echo "'+self.command+'"', self.command+' && echo ok',
                    self.command+' -t ../outside', self.command+' -s $env:HOME', self.command+' -k keyword']:
            self.assertEqual(experience.known_check(cmd), "")

    def test_original_and_replay_require_observed_nonempty_tests(self):
        task=store.create("verify",self.project)
        store.update(task,"completed")
        for i,output in enumerate(("", "Ran 0 tests in 0.0s\nOK", "Ran 3 tests in 0.01s\nOK (skipped=3)")):
            self.observed(task, output, str(i))
        self.assertFalse(experience.schedule())
        self.observed(task, "Ran 3 tests in 0.02s\n\nOK (skipped=1)")
        self.assertTrue(experience.schedule())
        exp=store.rows("SELECT * FROM experiments")[0]
        self.assertEqual((exp["command"],exp["candidate"]), (self.command,task))
        self.assertIn(self.command,store.get(exp["task"])["goal"])
        self.observed(exp["task"], "Ran 0 tests in 0.0s\nOK")
        store.update(exp["task"],"needs_user")
        experience.settle()
        self.assertEqual(store.rows("SELECT status FROM experiments")[0]["status"],"testing")
        self.observed(exp["task"],"Ran 2 tests in 0.01s\nOK", "retry")
        store.update(exp["task"],"completed")
        experience.settle()
        self.assertEqual(store.rows("SELECT status FROM experiments")[0]["status"],"accepted")
        self.assertFalse(experience.schedule())

    def test_existing_observations_keep_unknown_counts_on_migration(self):
        with store.db() as c:
            c.execute("DROP VIEW verified_checks")
            c.execute("ALTER TABLE checks DROP COLUMN test_count")
            c.execute("INSERT INTO checks VALUES(?,?,?,?,?,?,?)",
                      ("old","turn","item","project",self.command,0,1))
        experience.init()
        self.assertEqual(store.rows("SELECT test_count FROM checks"),[{"test_count":None}])
        self.assertFalse(store.rows("SELECT 1 FROM verified_checks"))

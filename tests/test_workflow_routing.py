import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import agenda, bench, capabilities, engine, projects, research, research_brief, store, workflows


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, "HOME", root))
        self.enterContext(patch.object(store, "DB", root/"db"))
        self.enterContext(patch.object(workflows, "configured_mcp", return_value=["fixture"]))
        store.init()
        capabilities.init()
        bench.init()
        agenda.init()
        research.init()
        workflows.init()

    def test_greenfield_route_uses_separate_workspace_and_is_saved(self):
        task = projects.submit("给陌生应用做 Markdown 导出插件", None)
        row = store.get(task)
        first = workflows.context_for(row)
        self.assertIn("host-extension", first)
        self.assertIn("fixture", first)
        self.assertTrue(Path(row["cwd"]).is_relative_to(store.HOME/"jobs"))
        self.assertEqual(len(store.rows("SELECT 1 FROM events WHERE name='workflow_selected'")), 1)
        self.assertEqual(workflows.context_for(dict(row, thread="test", turn="done")), "")
        self.assertEqual(workflows.route(dict(row, goal="分析数据分布")), "delivery")
        base = store.get(store.create("插件", row["cwd"], kind="bench_baseline"))
        self.assertEqual(workflows.context_for(base), "")

    def test_observations_require_distinct_domains_and_evidence(self):
        lesson = "先验证最小加载包再扩展功能"
        first, second = store.HOME/"a", store.HOME/"b"
        first.write_text("first test")
        second.write_text("different test")
        workflows.record("host-extension", "game", lesson, first)
        workflows.record("host-extension", "docs", lesson, first)
        self.assertEqual(workflows.learned("host-extension"), [])
        workflows.record("host-extension", "docs", lesson, second)
        self.assertEqual(workflows.learned("host-extension"), [lesson])

    def test_completed_work_collects_untrusted_candidate_once(self):
        task = projects.submit("给宿主做插件", None)
        root = Path(store.get(task)["cwd"])
        (root/"verified.log").write_text("Executed checks")
        (root/"workflow-observation.json").write_text(json.dumps(
            {"domain":"test", "lesson":"Verify the entry point first", "evidence":"verified.log"}))
        message = json.dumps(dict(status="completed",checkpoint="state",result="implemented"))
        engine.finish(task, message)
        engine.finish(task, message)
        self.assertEqual(len(store.rows("SELECT * FROM workflow_candidates")), 1)
        self.assertEqual(workflows.learned("host-extension"), [])

    def brief(self):
        fields = dict.fromkeys(("question","baseline","metric","falsifier","stop","pilot","coverage","conclusion"),"Details")
        return dict(fields, decision="pilot", searches=[dict(track=t,query=t,where="source",outcome="result")
                    for t in research_brief.TRACKS], resources=[dict(name="fixture",status="ready",check="opened")],
                    claims=[dict(role="fact", statement="Four words from the paper", qualification="scope",
                                 quote="Four words from the paper", arxiv="2412.01345v2",
                                 title="Evidence", section="S2")])

    def test_source_identity_scope_and_missing_pilot_inputs(self):
        brief = self.brief()
        def fetch(_):
            return "<title>Evidence</title><section id='S2'><p>Four words from the paper</p></section>"
        self.assertTrue(research_brief.audit(json.dumps(brief), fetch)["passed"])
        brief["claims"].append(dict(role="inference",statement="A broader claim",qualification="scope",basis=[2]))
        self.assertFalse(research_brief.audit(json.dumps(brief), fetch)["passed"])
        brief["claims"].pop()
        brief["claims"][0]["statement"] = "The paper proves a different conclusion"
        self.assertFalse(research_brief.audit(json.dumps(brief), fetch)["passed"])
        brief["claims"][0]["statement"] = brief["claims"][0]["quote"]
        brief["claims"][0]["section"] = "S3"
        self.assertFalse(research_brief.audit(json.dumps(brief), fetch)["passed"])
        brief["claims"] = []
        brief["resources"][0]["status"] = "missing"
        self.assertFalse(research_brief.audit(json.dumps(brief), fetch)["passed"])
        brief["decision"] = "defer"
        self.assertTrue(research_brief.audit(json.dumps(brief), fetch)["passed"])

    def test_worker_marks_untraceable_research_as_needs_user(self):
        task = projects.submit("Research assignment", None, kind="research")
        self.assertIn("research", workflows.context_for(store.get(task)))
        engine.finish(task, json.dumps(dict(status="completed",checkpoint="state",result="invented paper")))
        self.assertEqual(store.get(task)["state"], "needs_user")
        self.assertEqual(len(store.rows("SELECT 1 FROM events WHERE name='research_audit'")), 1)

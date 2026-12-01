"""Offline acceptance cases for research claims and paired token accounting."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from workbench import bench, capabilities, improve, research, store


DOI = "10.99999/fixture-a"
OTHER_DOI = "10.99999/fixture-b"
TOPIC = "缓存是否减少读取次数"


class TemporaryStore(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=store.ROOT)))
        self.enterContext(patch.object(store, "HOME", self.root))
        self.enterContext(patch.object(store, "DB", self.root / "workbench.sqlite3"))
        store.init()


class ResearchEvidenceTests(TemporaryStore):
    def setUp(self):
        super().setUp()
        research.init()
        self.transport = self.enterContext(patch.object(research.urllib.request, "urlopen", autospec=True))

    def paper(self, doi=DOI, title="缓存实验 A", abstract="摘要提到测试了缓存。"):
        message = {"DOI": doi, "title": [title], "abstract": abstract}
        self.transport.return_value = io.BytesIO(json.dumps({"message": message}).encode())
        return research.verify(doi, title)

    def test_fake_doi_is_rejected_without_registering_evidence(self):
        with self.assertRaisesRegex(ValueError, "DOI 格式无效"):
            research.verify("not-a-doi")
        self.transport.assert_not_called()
        missing = self.enterContext(HTTPError("fixture", 404, "Not Found", {}, io.BytesIO()))
        self.transport.side_effect = missing
        with self.assertRaisesRegex(ValueError, "Crossref 无此条目"):
            research.verify(DOI)
        self.transport.assert_called_once()
        self.assertEqual(store.rows("SELECT doi FROM papers"), [])
        with self.assertRaisesRegex(ValueError, "先核实文献身份"):
            research.source(DOI, "p. 1", "fulltext", "测试片段")
        self.assertEqual(store.rows("SELECT id FROM texts"), [])

    def test_mismatched_bibliographic_identity_is_rejected(self):
        for doi, title in [(OTHER_DOI, "预期题名"), (DOI, "另一篇题名")]:
            with self.subTest(doi=doi, title=title):
                record = {"message": {"DOI": doi, "title": [title]}}
                self.transport.return_value = io.BytesIO(json.dumps(record).encode())
                with self.assertRaisesRegex(ValueError, "书目身份与预期不符"):
                    research.verify(DOI, "预期题名")
        self.assertEqual(store.rows("SELECT doi FROM papers"), [])

    def test_quote_from_another_source_stays_rejected(self):
        self.paper()
        source = research.source(DOI, "第 2 页", "fulltext", "读取次数持平。")
        quote = "读取次数下降。"
        research.source(DOI, "第 3 页", "fulltext", quote)
        claim = research.claim(TOPIC, source, quote, quote, "原文事实", "支持")
        self.assertEqual(claim["status"], "rejected")
        with self.assertRaises(ValueError):
            research.review(claim["id"], True, "在另一页找到")
        item, = research.evidence(TOPIC)["claims"]
        self.assertEqual((item["doi"], item["locator"], item["status"]), (DOI, "第 2 页", "rejected"))

    def test_matching_abstract_cannot_verify_fulltext_details(self):
        quote = "摘要提到测试了缓存。"
        self.paper(abstract=quote)
        source, = store.rows("SELECT id FROM texts WHERE doi=? AND level='abstract'", (DOI,))
        claim = research.claim(TOPIC, source["id"], "十次重复均有改善。", quote, "原文事实", "支持")
        self.assertEqual(claim["status"], "abstract_only")
        with self.assertRaises(ValueError):
            research.review(claim["id"], True, "仅核对了摘要")
        item, = research.evidence(TOPIC)["claims"]
        self.assertEqual((item["quote"], item["status"]), (quote, "abstract_only"))

    def test_verified_opposing_evidence_preserves_both_conditions(self):
        for doi, title, locator, quote, stance in [
            (DOI, "实验 A", "表 1", "重复输入时读取次数下降。", "支持"),
            (OTHER_DOI, "实验 B", "表 2", "非重复输入时读取次数增加。", "反对"),
        ]:
            self.paper(doi, title)
            source = research.source(doi, locator, "fulltext", quote)
            claim = research.claim(TOPIC, source, quote, quote, "原文事实", stance)
            self.assertEqual(claim["status"], "quoted")
        evidence = research.evidence(TOPIC)
        self.assertTrue(evidence["conflict"])
        self.assertCountEqual([(c["doi"], c["locator"], c["quote"], c["stance"]) for c in evidence["claims"]], [
            (DOI, "表 1", "重复输入时读取次数下降。", "支持"), (OTHER_DOI, "表 2", "非重复输入时读取次数增加。", "反对")])
        context = research.context_for({"goal": TOPIC, "kind": "research"})
        self.assertIn(json.dumps(evidence, ensure_ascii=False), context)

    def test_conflict_requires_supported_evidence_on_both_sides(self):
        self.paper()
        quote = "重复输入时读取次数下降。"
        source = research.source(DOI, "结果段", "fulltext", quote)
        research.claim(TOPIC, source, quote, quote, "原文事实", "支持")
        self.paper(OTHER_DOI, "实验 B")
        other = research.source(OTHER_DOI, "附录", "fulltext", "换用随机输入后读取次数增加。")
        report = research.claim(TOPIC, other, "随机输入需要更多读取。", "随机输入后读取次数增加", "作者解释", "反对")
        self.assertEqual(report["status"], "review")
        self.assertFalse(research.evidence(TOPIC)["conflict"])
        research.review(report["id"], True, "已对照附录中随机输入的条件与指标")
        self.assertTrue(research.evidence(TOPIC)["conflict"])

    def test_review_requires_an_explicit_boolean_for_a_paraphrase(self):
        self.paper()
        source = research.source(DOI, "结果段", "fulltext", "重复输入时读取次数下降。")
        claim = research.claim(TOPIC, source, "所有输入均受益。", "重复输入时读取次数下降。", "作者解释", "支持")
        self.assertEqual(claim["status"], "review")
        with self.assertRaises(ValueError):
            research.review(claim["id"], "false", "原文只涵盖重复输入")
        research.review(claim["id"], False, "原文只涵盖重复输入")
        item, = research.evidence(TOPIC)["claims"]
        self.assertEqual(item["status"], "rejected")


class EngineeringReturnsTests(TemporaryStore):
    def setUp(self):
        super().setUp()
        bench.init()
        capabilities.init()
        fixture = self.root / "input.txt"
        fixture.write_text("mode=fast\n", encoding="utf-8")
        goal = "读取输入的 mode 字段"
        self.answer = json.dumps({"mode": "fast"})
        manifest = self.root / "manifest.json"
        manifest.write_text(json.dumps({"model": "fixture", "effort": "low", "cases": [{
            "id": "mode", "files": [fixture.name], "goal": goal, "expected": json.loads(self.answer)}]}), encoding="utf-8")
        suite = bench.from_manifest(manifest, repeat=1)
        baseline, = store.rows("SELECT task FROM benchmarks WHERE suite=? AND arm='baseline'", (suite,))
        self.baseline = baseline["task"]
        store.update(self.baseline, "completed", result=self.answer)
        self.usage(self.baseline, 150)
        self.projects = []
        for name in ("project-a", "project-b"):
            cwd = self.root / name
            cwd.mkdir()
            (cwd / fixture.name).write_bytes(fixture.read_bytes())
            project = store.create(goal, cwd, model="fixture", effort="low", sandbox="read-only")
            store.update(project, "completed", result=self.answer)
            self.usage(project, 20)
            self.projects.append(project)
        with store.db() as db:
            db.execute("INSERT INTO costs VALUES ('bootstrap', 10, 1)")

    def usage(self, task, tokens, turn="one"):
        with store.db() as db:
            db.execute("INSERT INTO usage(task, thread, turn, tokens) VALUES(?,?,?,?)", (task, task, turn, tokens))

    def pair_projects(self):
        for project in self.projects:
            bench.compare_project(project, self.baseline)

    def assert_unknown_net(self):
        net = improve.ledger()["net"]
        self.assertIsNone(net["net_tokens"])
        self.assertIn("尚不可确定", net["message"])
        self.assertNotIn("配对样本累计净收益", net["message"])
        return net

    def test_complete_measurements_allow_a_numeric_net(self):
        self.pair_projects()
        net = improve.ledger()["net"]
        self.assertEqual((net["paired_projects"], net["paired_project_savings"], net["observed_investment"],
                          net["net_tokens"]), (2, 260, 160, 100))
        self.assertIn("净收益 100 token", net["message"])

    def test_unknown_turn_on_either_side_prevents_pairing(self):
        for task in (self.projects[0], self.baseline):
            with self.subTest(task=task):
                self.usage(task, None, "unknown-turn")
                with self.assertRaisesRegex(ValueError, "用量未知"):
                    bench.compare_project(self.projects[0], self.baseline)
                self.assertEqual(self.assert_unknown_net()["paired_projects"], 0)
                with store.db() as db:
                    db.execute("DELETE FROM usage WHERE task=? AND turn='unknown-turn'", (task,))

    def test_last_turn_missing_after_measured_turn_cannot_be_paired(self):
        project = self.projects[0]
        store.update(project, thread="recorded-thread", turn="missing-turn")
        with self.assertRaisesRegex(ValueError, "用量未知"):
            bench.compare_project(project, self.baseline)
        self.assertEqual(self.assert_unknown_net()["paired_projects"], 0)

    def test_incomplete_historical_comparison_withholds_savings(self):
        self.pair_projects()
        with store.db() as db:
            db.execute("UPDATE comparisons SET actual_tokens=NULL WHERE project_task=?", (self.projects[0],))
        self.assertIsNone(self.assert_unknown_net()["paired_project_savings"])

    def test_unknown_investment_turn_blocks_even_positive_gross_savings(self):
        self.pair_projects()
        trial = store.create("检查索引", self.root, kind="improve")
        store.update(trial, "completed")
        self.usage(trial, None)
        self.assertEqual(self.assert_unknown_net()["paired_project_savings"], 260)

    def test_completed_investment_with_no_usage_rows_blocks_net(self):
        self.pair_projects()
        trial = store.create("复验", self.root, kind="replay")
        store.update(trial, "completed")
        self.assertEqual(self.assert_unknown_net()["observed_investment"], 160)
        self.usage(trial, 0)
        self.assertEqual(improve.ledger()["net"]["net_tokens"], 100)

    def test_missing_bootstrap_blocks_even_fully_measured_pairs(self):
        self.pair_projects()
        with store.db() as db:
            db.execute("DELETE FROM costs WHERE label='bootstrap'")
        self.assertEqual(self.assert_unknown_net()["paired_project_savings"], 260)

    def test_an_incomplete_cost_besides_bootstrap_blocks_net(self):
        self.pair_projects()
        with store.db() as db:
            db.execute("INSERT INTO costs VALUES ('复核', 4, 0)")
        self.assertEqual(self.assert_unknown_net()["observed_investment"], 164)

    def test_null_cost_amount_is_unknown_even_if_marked_complete(self):
        self.pair_projects()
        with store.db() as db:
            db.execute("INSERT INTO costs VALUES ('历史投入', NULL, 1)")
        self.assertEqual(self.assert_unknown_net()["observed_investment"], 160)


if __name__ == "__main__":
    unittest.main()

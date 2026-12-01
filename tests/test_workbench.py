import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import bench, capabilities as cap, experience, projects, research, store as st


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.tmp=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(st,"HOME",self.tmp/"data"))
        self.enterContext(patch.object(st,"DB",self.tmp/"data"/"test.sqlite3"))
        st.init()
        bench.init()
        cap.init()
        experience.init()
        research.init()

    def test_project_isolation(self):
        project=self.tmp/"project"
        project.mkdir()
        (project/"sample.txt").write_text("old")
        t=st.get(projects.submit("deliver",project))
        (Path(t["cwd"])/"sample.txt").write_text("new")
        self.assertEqual((project/"sample.txt").read_text(),"old")
        self.assertEqual(t["source_dir"],str(project))

    def test_held_out_pwm_and_ambiguous_configuration(self):
        raw=b"""/* TIM_OC1Init(TIM1, bad); */ TIM_OC4Init(TIM3, &s);
        GPIO_Init(GPIOB,&gpio); gpio.GPIO_Pin=GPIO_Pin_8;
        t.TIM_Period = 3000 - 1; t.TIM_Prescaler = 20-1;"""
        self.assertEqual(cap.pwm(raw),dict(timer="TIM3",channel=4,pin="PB8",arr=2999,psc=19))
        with self.assertRaises(ValueError):cap.pwm(raw+b"\nTIM_OC2Init(TIM2, &s);")

    def test_versions_scope_and_holdout(self):
        for version in ("a","b"):
            cap.register("Unit tests",version,"project1","fixture","run test suite",{"version":version},"local")
        self.assertEqual(cap.search("tests","project1")[0]["version"],"b")
        self.assertEqual(cap.search("tests","different"),[])
        cap.activate("Unit tests","a","project1")
        self.assertEqual(cap.search("tests","project1")[0]["version"],"a")

    def test_invalid_doi_wrong_claim_abstract_and_conflict(self):
        paper={"DOI":"10.1000/test","title":["Example"],"author":[{"family":"Doe"}],
               "container-title":["Test"],"issued":{"date-parts":[[2025]]},"abstract":"Abstract only."}
        with patch.object(research,"lookup",return_value=paper):
            with self.assertRaises(ValueError):research.verify("10.1000/unrelated")
            valid=research.verify("10.1000/test","Example")
            with self.assertRaises(ValueError):research.verify("10.1000/test","Wrong title")
        with patch.object(research,"lookup",side_effect=ValueError("Crossref 无此条目")):
            with self.assertRaises(ValueError):research.verify("10.1000/nonexistent")
        doi=valid["doi"]
        abstract=st.rows("SELECT id FROM texts")[0]["id"]
        self.assertEqual(research.claim("T",abstract,"Claim","Abstract only.","原文事实","支持")["status"],"abstract_only")
        source=research.source(doi,"section 2, synthetic fixture","fulltext","A wins on X. A loses on Y.")
        self.assertEqual(research.claim("T",source,"False","Missing quote","原文事实","支持")["status"],"rejected")
        wrong=research.claim("T",source,"A wins everywhere.","A wins on X.","原文事实","支持")
        self.assertEqual(wrong["status"],"review")
        research.review(wrong["id"],False,"试验只覆盖 X")
        for text,side in [("A wins on X.","支持"),("A loses on Y.","反对")]:
            research.claim("T",source,text,text,"原文事实",side)
        self.assertTrue(research.evidence("T")["conflict"])

    def test_benchmark_snapshot_order_and_net(self):
        (self.tmp/"sample.txt").write_text("1")
        manifest=self.tmp/"sample.json"
        manifest.write_text(json.dumps({"model":"test","effort":"low","cases":[{"id":"a",
           "goal":"Count","files":["sample.txt"],"expected":{"count":1}}]}))
        bench.save_profile("before")
        suite=bench.from_manifest(manifest,"before","workbench",2)
        samples=st.rows("SELECT * FROM benchmarks WHERE suite=? ORDER BY rowid",(suite,))
        self.assertEqual([s["arm"] for s in samples],["before","workbench","workbench","before"])
        self.assertIsNone(bench.net()["net_tokens"])
        self.assertEqual(bench.profiles_for(samples[0]["task"]),[])

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import bench, capabilities as cap, header_index as index, improve, store as st


class HeaderIndexTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data = self.root/"data"
        self.enterContext(patch.object(st, "HOME", data))
        self.enterContext(patch.object(st, "DB", data/"test.sqlite3"))
        st.init()
        cap.init()
        bench.init()
        self.project = self.root/"projects"/"board"
        self.headers = self.project/"Hardware"
        self.headers.mkdir(parents=True)
        (self.project/"User").mkdir()
        self.main = self.project/"User"/"main.c"
        self.main.write_text('void run(void) { PWM_Init(); PWM_Set(4); }')
        self.api = self.headers/"PWM.h"
        self.api.write_text("#ifndef PWM_H\n#define PWM_H\nvoid PWM_Init(void);\nvoid PWM_Set(unsigned n);\n#endif")
        cap.permit(self.project.parent, "keil")

    def test_comments_strings_macros_duplicate_and_malformed_headers(self):
        self.main.write_text('printf("Text_Only()"); /* Comment_Only(); */ PWM_Init(); PWM_Set(1);\n'
                             '// Old();\n#define BODY Macro_Only()\nBroken(); Valid(); Hidden(); Alias();')
        self.api.write_text(self.api.read_text()+'\nvoid Text_Only(); void Comment_Only(); void Old();\n'
                            'void Macro_Only(); void Broken()；\nint *Valid(unsigned x);\n'
                            'typedef int Alias(void);\nstatic int impl(void) { return Hidden(); }',
                            encoding='utf-8')
        (self.headers/"other.h").write_text("void PWM_Set(unsigned x);")
        self.assertEqual(index.lookup(index.snapshot(self.project)), {"PWM_Init":"PWM.h","Valid":"PWM.h"})

    def test_idle_publishes_once_and_supplies_only_requested_current_symbols(self):
        st.configure("idle_enabled", "0")
        improve.idle()
        self.assertFalse(st.rows("SELECT 1 FROM trials"))
        st.configure("idle_enabled", "1")
        improve.idle()
        self.assertFalse(st.rows("SELECT 1 FROM tasks WHERE kind='improve'"))
        self.assertEqual(improve.ledger()["trials"][0]["tokens"], 0)
        task = st.create("定位 PWM_Set", self.project)
        payload = json.loads(cap.context_for(st.get(task)))[0]
        self.assertEqual(payload["headers"], {"PWM_Set":"PWM.h"})
        with patch.object(index, "lookup", side_effect=AssertionError("reparsed unchanged source")):
            index.scan()
        self.api.rename(self.headers/"Driver.h")
        self.assertEqual(cap.context_for(st.get(task)), "")
        index.scan()
        self.assertEqual(json.loads(cap.context_for(st.get(task)))[0]["headers"], {"PWM_Set":"Driver.h"})
        self.main.write_text("void run(void) {}")
        index.scan()
        self.assertFalse(st.rows("SELECT 1 FROM assets WHERE active=1"))
        self.main.write_text('void run(void) { PWM_Init(); PWM_Set(4); }')
        index.scan()
        self.assertEqual(json.loads(cap.context_for(st.get(task)))[0]["headers"], {"PWM_Set":"Driver.h"})
        self.assertEqual(len(st.rows("SELECT 1 FROM trials")), 4)

    def test_publish_and_trial_rollback_together(self):
        with st.db() as c:
            c.execute("""CREATE TRIGGER stop_trial BEFORE INSERT ON trials
                         BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            index.scan()
        self.assertFalse(st.rows("SELECT 1 FROM assets"))

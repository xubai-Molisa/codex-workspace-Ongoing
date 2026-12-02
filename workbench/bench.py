"""Paired, frozen, independently scored tasks from real STM32 firmware."""
import hashlib
import json
from pathlib import Path
import shutil
import statistics
import time
import uuid

from . import store as st


CASES = {
    "6-4": {"timer":"TIM2","channel":2,"pin":"PA1","arr":19999,"psc":71},
    "6-5": {"timer":"TIM2","channel":3,"pin":"PA2","arr":99,"psc":35},
}
REQUEST = """核对当前目录的 PWM.c。找出有效配置而非被注释的备选代码。请在 result 中仅返回一个 JSON 对象，
包含 timer（如 TIM1）、channel（整数）、pin（如 PB9）、arr 和 psc（写入寄存器的整数）。"""


def init():
    with st.db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS benchmarks
          (suite TEXT,case_id TEXT,rep INTEGER,arm TEXT,task TEXT UNIQUE,sha TEXT,expected TEXT,
           PRIMARY KEY(suite,case_id,rep,arm))""")
        c.execute("CREATE TABLE IF NOT EXISTS profiles(name TEXT PRIMARY KEY, assets TEXT, ts REAL)")
        c.execute("CREATE TABLE IF NOT EXISTS assignments(task TEXT PRIMARY KEY,profile TEXT)")
        c.execute("""CREATE TABLE IF NOT EXISTS comparisons(project_task TEXT PRIMARY KEY,baseline_task TEXT,
            suite TEXT,case_id TEXT,actual_tokens INTEGER,baseline_tokens INTEGER,score INTEGER,ts REAL)""")
        c.execute("CREATE TABLE IF NOT EXISTS costs(label TEXT PRIMARY KEY,tokens INTEGER,complete INTEGER)")


def save_profile(name):
    init()
    if not name.strip():raise ValueError("请输入版本名称")
    assets=st.rows("SELECT * FROM assets WHERE active=1")
    with st.db() as c:
        c.execute("INSERT INTO profiles VALUES(?,?,?)",(name,json.dumps(assets,ensure_ascii=False),time.time()))


def profiles_for(task):
    result=st.rows("SELECT p.assets FROM assignments a JOIN profiles p ON a.profile=p.name WHERE a.task=?",(task,))
    return json.loads(result[0]["assets"]) if result else None


def from_manifest(file, left="baseline",right="workbench",repeat=2):
    """Manifest fixtures and scalar JSON answers; never execute a benchmark author's shell commands."""
    init()
    path=Path(file).resolve(strict=True)
    m=json.loads(path.read_text("utf-8-sig"))
    if not 1<=repeat<=20 or left==right:raise ValueError("重复次数或组别无效")
    for name in (left,right):
        if name not in {"baseline","workbench"} and not st.rows("SELECT 1 FROM profiles WHERE name=?",(name,)):
            raise ValueError("未知能力快照 "+name)
    suite=uuid.uuid4().hex[:10]
    ordered=[]
    for idx,case in enumerate(m["cases"]):
        inputs={}
        for rel in case["files"]:
            source=(path.parent/rel).resolve(strict=True)
            if not source.is_relative_to(path.parent) or not source.is_file() or Path(rel).is_absolute():
                raise ValueError("样本文件超出清单目录")
            inputs[Path(rel).as_posix()]=source.read_bytes()
        expected=case["expected"]
        if not isinstance(expected,dict) or not expected or not inputs:raise ValueError("缺少样本或验收项")
        sha=hashlib.sha256()
        for rel,raw in sorted(inputs.items()):
            sha.update(json.dumps([rel,hashlib.sha256(raw).hexdigest()]).encode())
        for rep in range(1,repeat+1):
            for arm in ((left,right) if rep%2 else (right,left)):
                cwd=st.HOME/"bench"/suite/str(idx)/str(rep)/("a" if arm==left else "b")
                cwd.mkdir(parents=True)
                for rel,raw in inputs.items():
                    dest=cwd/rel
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    dest.write_bytes(raw)
                ordered.append((str(case["id"]),rep,arm,cwd,case["goal"],sha.hexdigest(),json.dumps(expected)))
    for cid,rep,arm,cwd,goal,sha,expected in ordered:
        t=st.create(goal,cwd,kind="bench_baseline" if arm=="baseline" else "bench_workbench",
                    model=m["model"],effort=m["effort"],sandbox="read-only")
        with st.db() as c:
            c.execute("INSERT INTO benchmarks VALUES(?,?,?,?,?,?,?)",(suite,cid,rep,arm,t,sha,expected))
            if arm not in {"baseline","workbench"}:
                c.execute("INSERT INTO assignments VALUES(?,?)",(t,arm))
    return suite


def freeze(source, baseline_only=False, repetitions=2, model="", effort="low"):
    init()
    suite=uuid.uuid4().hex[:10]
    model=model or st.setting("bench_model","gpt-6.2-sol")
    manifest=[]
    for case_id, expected in CASES.items():
        files=sorted(Path(source).glob(case_id+" */Hardware/PWM.c"))
        if len(files)!=1:
            raise ValueError(f"无法确定唯一原始样本 {case_id}")
        raw=files[0].read_bytes()
        sha=hashlib.sha256(raw).hexdigest()
        for rep in range(1,repetitions+1):
            arms=["baseline"] if baseline_only else (["baseline","workbench"] if rep%2 else ["workbench","baseline"])
            for arm in arms:
                cwd=st.HOME/"bench"/suite/case_id/str(rep)/arm
                cwd.mkdir(parents=True)
                (cwd/"PWM.c").write_bytes(raw)
                task=st.create(REQUEST,cwd,kind="bench_"+arm,model=model,effort=effort,sandbox="read-only")
                manifest.append((suite,case_id,rep,arm,task,sha,json.dumps(expected)))
    with st.db() as c:
        c.executemany("INSERT INTO benchmarks VALUES(?,?,?,?,?,?,?)",manifest)
    return suite


def add_workbench(suite):
    for r in st.rows("SELECT * FROM benchmarks WHERE suite=? AND arm='baseline'",(suite,)):
        if st.rows("SELECT 1 FROM benchmarks WHERE suite=? AND case_id=? AND rep=? AND arm='workbench'",
                   (suite,r["case_id"],r["rep"])):
            continue
        src=st.get(r["task"])
        cwd=Path(src["cwd"]).parent/"workbench"
        cwd.mkdir(exist_ok=True)
        raw=(Path(src["cwd"])/"PWM.c").read_bytes()
        if hashlib.sha256(raw).hexdigest()!=r["sha"]:
            raise ValueError("冻结样本已变化")
        (cwd/"PWM.c").write_bytes(raw)
        task=st.create(REQUEST,cwd,kind="bench_workbench",model=src["model"],effort=src["effort"],sandbox="read-only")
        with st.db() as c:
            c.execute("INSERT INTO benchmarks VALUES(?,?,?,?,?,?,?)",
                      (suite,r["case_id"],r["rep"],"workbench",task,r["sha"],r["expected"]))


# Include a NULL measurement when execution is recorded but its usage row is missing.
# A queued benchmark with no execution history has incurred no observed investment.
USAGE_WITH_GAPS = """WITH task_usage AS (
    SELECT task,tokens,duration FROM usage
    UNION ALL
    SELECT t.id,NULL,0 FROM tasks t
    WHERE (t.turn IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM usage u WHERE u.task=t.id AND u.thread=t.thread AND u.turn=t.turn))
       OR (t.turn IS NULL AND NOT EXISTS (SELECT 1 FROM usage u WHERE u.task=t.id)
           AND (t.state IN ('running','approval','completed') OR EXISTS (
               SELECT 1 FROM events e WHERE e.task=t.id AND e.name='running')))
) """


def metrics(ids):
    usage = st.rows(USAGE_WITH_GAPS + "SELECT tokens,duration FROM task_usage WHERE task=?", (ids,))
    return (sum(r["tokens"] for r in usage) if usage and all(r["tokens"] is not None for r in usage) else None,
            sum(r["duration"] for r in usage))


def report(suite):
    results=[]
    for r in st.rows("SELECT * FROM benchmarks WHERE suite=? ORDER BY case_id,rep,arm",(suite,)):
        t=st.get(r["task"])
        expected=json.loads(r["expected"])
        try:
            answer=json.loads(t["result"].strip().removeprefix("\x60\x60\x60json").removesuffix("\x60\x60\x60"))
        except ValueError:
            answer={}
        if not isinstance(answer,dict):
            answer={}
        score=sum(expected[k]==answer.get(k) for k in expected)
        tokens,active=metrics(t["id"])
        events=st.rows("SELECT ts,name FROM events WHERE task=? ORDER BY seq",(t["id"],))
        waits={"quota_wait":0.0,"approval":0.0,"needs_user":0.0}
        for a,b in zip(events,events[1:]):
            if a["name"] in waits:
                waits[a["name"]]+=max(0,b["ts"]-a["ts"])
        results.append(dict(case=r["case_id"],rep=r["rep"],arm=r["arm"],task=t["id"],state=t["state"],
                    answer=answer,score=score,max_score=len(expected),tokens=tokens,active_s=round(active,2),
                    elapsed_s=round(t["updated"]-t["created"],2),wait_s=waits,sha256=r["sha"]))
    stats={}
    for arm in dict.fromkeys(r["arm"] for r in results):
        group=[r for r in results if r["arm"]==arm and r["state"]=="completed"]
        stats[arm]={k:{"median":statistics.median(vals),"min":min(vals),"max":max(vals)} for k in
                    ("score","tokens","active_s","elapsed_s") if (vals:=[r[k] for r in group if r[k] is not None])}
    return {"suite":suite,"samples":results,"summary":stats}


def compare_project(task,reference):
    """Count real use only when task, runtime, input and quality match a measured baseline."""
    t,b=st.get(task),st.get(reference)
    row=st.rows("SELECT * FROM benchmarks WHERE task=? AND arm='baseline'",(reference,))
    if not row or t["kind"]!="project" or any(t[k]!=b[k] for k in ("goal","model","effort","sandbox")):
        raise ValueError("任务、模型、推理或权限不同")
    if t["state"]!="completed" or b["state"]!="completed": raise ValueError("双方都须完成")
    def tree(cwd):
        base=Path(cwd)
        return {str(p.relative_to(base)):hashlib.sha256(p.read_bytes()).hexdigest() for p in base.rglob("*")
                if p.is_file() and ".git" not in p.relative_to(base).parts}
    if tree(t["cwd"])!=tree(b["cwd"]):raise ValueError("输入文件不一致")
    expected=json.loads(row[0]["expected"])
    for x in (t,b):
        answer=json.loads(x["result"])
        if any(answer.get(k)!=v for k,v in expected.items()):raise ValueError("验收未全部通过")
    actual,baseline=metrics(task)[0],metrics(reference)[0]
    if None in (actual,baseline):raise ValueError("用量未知")
    with st.db() as c:
        c.execute("INSERT OR REPLACE INTO comparisons VALUES(?,?,?,?,?,?,?,?)",
                  (task,reference,row[0]["suite"],row[0]["case_id"],actual,baseline,len(expected),time.time()))


def net():
    with st.db() as c:
        c.execute("BEGIN")  # Use the same snapshot for costs, usage and verified pairs.
        costs = c.execute("SELECT label,tokens,complete FROM costs").fetchall()
        investment = c.execute(USAGE_WITH_GAPS + """SELECT SUM(u.tokens) AS known,
            COUNT(*) - COUNT(u.tokens) AS missing FROM task_usage u JOIN tasks t ON t.id=u.task
            WHERE t.kind IN ('acceptance','bench_baseline','bench_workbench','improve','replay','prepare')""").fetchone()
        pairs = c.execute("""SELECT COUNT(*) AS projects,
            CASE WHEN COUNT(baseline_tokens-actual_tokens)=COUNT(*)
                 THEN SUM(baseline_tokens-actual_tokens) END AS savings FROM comparisons""").fetchone()

    observed = (investment["known"] or 0) + sum(r["tokens"] for r in costs if r["tokens"] is not None)
    complete = (investment["missing"] == 0 and any(r["label"] == "bootstrap" for r in costs)
                and all(r["complete"] == 1 and r["tokens"] is not None for r in costs))
    gross = pairs["savings"]
    net_tokens = gross - observed if complete and gross is not None else None
    message = f"已记录投入 {observed:,} token，已配对的真实项目 {pairs['projects']} 个。"
    message += f"配对样本累计净收益 {net_tokens:,} token。" if net_tokens is not None else "完整净收益尚不可确定。"
    return {"observed_investment": observed, "paired_project_savings": gross,
            "net_tokens": net_tokens, "paired_projects": pairs["projects"], "message": message}

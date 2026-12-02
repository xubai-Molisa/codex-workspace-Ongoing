"""Idle maintenance for project capabilities and independent replay of observed test runs."""
import hashlib
import json
from pathlib import Path
import time

from . import capabilities as cap, experience, header_index, prepare, store as st


def sha(data):
    return hashlib.sha256(data).hexdigest()


def catalog():
    """Inspect controlled manifest types; project hooks and build commands are never launched here."""
    for root in st.rows("SELECT * FROM roots ORDER BY path"):
        base=Path(root["path"])
        if not base.is_dir():
            continue
        pattern={"keil":"*/*.uvprojx","skills":"*/SKILL.md","projects":"*/README.md"}[root["kind"]]
        for p in sorted(base.glob(pattern)):
            if p.is_symlink() or not p.resolve().is_relative_to(base) or p.stat().st_size>2_000_000:
                continue
            raw=p.read_bytes()
            version=sha(raw)[:12]
            name=p.parent.name
            project=str(p.parent.resolve()) if root["kind"]=="keil" else "*"
            if st.rows("SELECT 1 FROM assets WHERE source=? AND version=?",(str(p),version)):
                continue
            if root["kind"]=="keil":
                try:
                    data=cap.inspect_project(p)
                except (ValueError,cap.ET.ParseError):
                    continue
                desc=f"Keil {data['device']} {name} 工程入口，已解析工程清单。"
            else:
                txt=cap.code_text(raw)
                title=next((line.strip("# ") for line in txt.splitlines() if line.startswith("# ")),name)
                data={"entry":str(p),"check":"文档可读","title":title}
                desc=next((ln[12:] for ln in txt.splitlines() if ln.startswith("description:")),
                          title)[:450]
            cap.register(name,version,project,str(p),desc,data,"本地来源；外部分发需核对许可")


def settle():
    for trial in st.rows("""SELECT trials.*,tasks.state,tasks.result FROM trials JOIN tasks ON tasks.id=trials.task
                          WHERE trials.status='testing' AND tasks.state IN ('completed','failed','cancelled')"""):
        spec=json.loads(trial["evidence"])
        try:
            proposed=json.loads(trial["result"])
            names=spec["train"]
            maps=proposed["headers"]
            good=isinstance(maps,dict) and all(maps.get(k)==v for k,v in names.items())
            holdout=spec["holdout"]
            # The holdout symbol wasn't identified in the question; the card should cover the reusable API.
            passed=good and all(maps.get(k)==v for k,v in holdout.items())
            if not passed:
                raise ValueError("未通过已见或保留的符号定位用例")
            all_symbols={**names,**holdout}
            compact=json.dumps(all_symbols,ensure_ascii=False)
            if len(compact.encode())>=spec["input_bytes"]:
                raise ValueError("未减少需要读取的上下文")
            evidence={"headers":all_symbols,"input_bytes":spec["input_bytes"],
                      "lookup_bytes":len(compact.encode()),"holdout":len(holdout),"trial":trial["task"],
                      "limits":"仅验证符号到头文件映射；未验证硬件"}
            status="accepted"
        except (ValueError,TypeError,KeyError,AttributeError) as exc:
            status="rejected"
            evidence={"reason":str(exc),"sample":spec}
        with st.db() as c:
            changed=c.execute("UPDATE trials SET status=?,evidence=? WHERE id=? AND status='testing'",
                              (status,json.dumps(evidence,ensure_ascii=False),trial["id"])).rowcount
            if changed and status=="accepted" and not c.execute(
                    "SELECT 1 FROM trials WHERE source=? AND task IS NULL",(trial["source"],)).fetchone():
                cap.register(header_index.NAME,trial["signature"][:12],trial["source"],trial["source"],
                             "定位本工程 API 函数 所在头文件 "+" ".join(all_symbols),
                             evidence,"本机项目，分发许可未核实",connection=c)


def idle():
    experience.init()
    experience.settle()
    settle()
    if st.setting("idle_enabled","1")!="1":
        return
    if float(st.setting("scan_after","0"))>time.time():
        prepare.schedule()
        return
    st.configure("scan_after",time.time()+60)
    catalog()
    if st.rows("SELECT 1 FROM tasks WHERE kind IN ('improve','replay','prepare') AND state IN ('queued','running','approval','quota_wait','retry_wait','recovering')"):
        return
    # Pending foreground work takes priority, including a project awaiting quota.
    if st.rows("SELECT 1 FROM tasks WHERE kind NOT IN ('improve','replay','prepare') AND state IN ('queued','running','recovering','quota_wait','retry_wait')"):
        return
    if experience.schedule():return
    header_index.scan()
    st.configure("scan_after",time.time()+300)
    prepare.schedule()


def ledger():
    by_kind=st.rows("""SELECT t.kind,COUNT(*) turns,SUM(u.tokens) known_tokens,
             SUM(u.tokens IS NULL) unknown_turns,ROUND(SUM(u.duration),2) active_seconds
             FROM usage u JOIN tasks t ON t.id=u.task GROUP BY t.kind""")
    from .bench import net
    return {"by_kind":by_kind,"net":net(),
            "reuses":st.rows("""SELECT name,version,COUNT(*) uses,
             SUM(t.kind='project') project_uses FROM hits h JOIN tasks t ON t.id=h.task GROUP BY name,version"""),
            "trials":st.rows("""SELECT x.*, CASE WHEN x.task IS NULL THEN 0 ELSE (SELECT SUM(tokens) FROM usage u WHERE u.task=x.task) END tokens,
                              (SELECT COUNT(*) FROM hits h JOIN tasks t ON t.id=h.task
                                WHERE h.version=substr(x.signature,1,12) AND t.kind='project'
                                AND COALESCE(NULLIF(t.source_dir,''),t.cwd)=x.source) uses
                              FROM trials x ORDER BY id DESC LIMIT 50""")+
                     st.rows("""SELECT e.task,e.project source,e.command hypothesis,e.status,e.reason evidence,
                             (SELECT SUM(tokens) FROM usage u WHERE u.task=e.task) tokens,
                             (SELECT COUNT(*) FROM hits WHERE version=substr(e.id,1,12)) uses
                             FROM experiments e ORDER BY created DESC LIMIT 30""")}

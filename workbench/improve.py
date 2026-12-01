"""Idle queue. Model proposals are inert data until checked against source and a holdout."""
import hashlib
import json
from pathlib import Path
import re
import time

from . import capabilities as cap, experience, store as st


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


def cases():
    """Use component APIs referenced by actual application code as a reproducible engineering task."""
    output=[]
    for row in st.rows("SELECT path FROM roots WHERE kind='keil'"):
        for entry in sorted(Path(row["path"]).glob("*/User/main.c")):
            root=entry.parent.parent
            if not entry.resolve().is_relative_to(Path(row["path"])):
                continue
            sources=[p for p in sorted((root/"Hardware").glob("*.h")) if p.stat().st_size<24000]
            main=cap.code_text(entry.read_bytes())
            called=set(re.findall(r"\b([A-Za-z]\w*_\w+)\s*\(",main))
            relevant={}
            for p in sources:
                declared=set(re.findall(r"\b([A-Za-z]\w*_\w+)\s*\([^;{}]*\)\s*;",cap.code_text(p.read_bytes())))
                for sym in sorted(called & declared):
                    relevant[sym]=p.name
            if len(relevant)>=2:
                seed=sha(entry.read_bytes()+b"".join(p.read_bytes() for p in sources))
                output.append((root,seed,sources,dict(sorted(relevant.items()))))
    return output


def settle():
    for trial in st.rows("""SELECT trials.*,tasks.state,tasks.result FROM trials JOIN tasks ON tasks.id=trials.task
                          WHERE trials.status='testing' AND tasks.state IN ('completed','failed','cancelled','needs_user')"""):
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
            cap.register("组件头文件索引",trial["signature"][:12],trial["source"],trial["source"],
                         "定位本工程 API 函数 所在头文件 "+" ".join(all_symbols),
                         evidence,"本机项目，分发许可未核实")
            status="accepted"
        except (ValueError,TypeError,KeyError,AttributeError) as exc:
            status="rejected"
            evidence={"reason":str(exc),"sample":spec}
        with st.db() as c:
            c.execute("UPDATE trials SET status=?,evidence=? WHERE id=?",
                      (status,json.dumps(evidence,ensure_ascii=False),trial["id"]))


def idle():
    experience.init()
    experience.settle()
    settle()
    if st.setting("idle_enabled","1")!="1" or float(st.setting("scan_after","0"))>time.time():
        return
    st.configure("scan_after",time.time()+60)
    catalog()
    if st.rows("SELECT 1 FROM tasks WHERE kind IN ('improve','replay') AND state IN ('queued','running','approval','quota_wait','retry_wait','recovering')"):
        return
    # Pending foreground work takes priority, including a project awaiting quota.
    if st.rows("SELECT 1 FROM tasks WHERE kind NOT IN ('improve','replay') AND state IN ('queued','running','recovering','quota_wait','retry_wait')"):
        return
    if experience.schedule():return
    snapshots=cases()
    for root,signature,headers,symbols in sorted(snapshots,key=lambda v:-len(v[3])):
        previous=st.rows("SELECT status,created FROM trials WHERE signature=? AND source=? ORDER BY id DESC LIMIT 1",
                         (signature,str(root)))
        if previous:
            continue
        trialroot=st.HOME/"trials"/(signature[:12]+"-"+sha(str(root).encode())[:6])
        trialroot.mkdir(parents=True,exist_ok=True)
        for h in headers:
            (trialroot/h.name).write_bytes(h.read_bytes())
        train=dict(list(symbols.items())[:-1])
        hidden=dict(list(symbols.items())[-1:])
        size=sum(h.stat().st_size for h in headers)
        prompt=("整理副本中的头文件，使后续查找组件函数时只需读索引。"
                "从声明提取函数名到头文件名的完整映射，result 仅填写 JSON 对象，形如 "
                '{"headers":{"Example_Init":"Example.h"}}。不需要写文件。验收会抽查 '+", ".join(train))
        task=st.create(prompt,trialroot,kind="improve",sandbox="read-only",effort="low")
        with st.db() as c:
            c.execute("INSERT INTO trials(task,source,signature,hypothesis,status,evidence,created) VALUES(?,?,?,?,'testing',?,?)",
                      (task,str(root),signature,"用可检验的 API 索引减少查找工程头文件时的上下文",
                       json.dumps({"train":train,"holdout":hidden,"input_bytes":size}),time.time()))
        break
    else:
        # Every current hypothesis has evidence. Keep observing changes without spending tokens on duplicates.
        st.configure("scan_after",time.time()+300)


def ledger():
    by_kind=st.rows("""SELECT t.kind,COUNT(*) turns,SUM(u.tokens) known_tokens,
             SUM(u.tokens IS NULL) unknown_turns,ROUND(SUM(u.duration),2) active_seconds
             FROM usage u JOIN tasks t ON t.id=u.task GROUP BY t.kind""")
    from .bench import net
    return {"by_kind":by_kind,"net":net(),
            "reuses":st.rows("""SELECT name,version,COUNT(*) uses,
             SUM(t.kind='project') project_uses FROM hits h JOIN tasks t ON t.id=h.task GROUP BY name,version"""),
            "trials":st.rows("""SELECT x.*, (SELECT SUM(tokens) FROM usage u WHERE u.task=x.task) tokens,
                              (SELECT COUNT(*) FROM hits h JOIN tasks t ON t.id=h.task
                                WHERE h.version=substr(x.signature,1,12) AND t.kind='project') uses
                              FROM trials x ORDER BY id DESC LIMIT 50""")+
                     st.rows("""SELECT e.task,e.project source,e.command hypothesis,e.status,e.reason evidence,
                             (SELECT SUM(tokens) FROM usage u WHERE u.task=e.task) tokens,
                             (SELECT COUNT(*) FROM hits WHERE version=substr(e.id,1,12)) uses
                             FROM experiments e ORDER BY created DESC LIMIT 30""")}

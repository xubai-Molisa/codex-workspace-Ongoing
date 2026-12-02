"""Versioned local assets and deterministic checks. Project files are read as data."""
import hashlib
from contextlib import nullcontext
import json
from pathlib import Path
import re
import time
import xml.etree.ElementTree as ET

from . import store as st


def init():
    from . import experience
    experience.init()
    with st.db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS assets (
          name TEXT, version TEXT, project TEXT, source TEXT, description TEXT, evidence TEXT,
          license TEXT, active INTEGER, verified REAL, PRIMARY KEY(name,version,project));
        CREATE TABLE IF NOT EXISTS hits (task TEXT, name TEXT, version TEXT, ts REAL,
          PRIMARY KEY(task,name,version));
        CREATE TABLE IF NOT EXISTS trials (id INTEGER PRIMARY KEY, task TEXT UNIQUE, source TEXT,
          signature TEXT, hypothesis TEXT, status TEXT, evidence TEXT, created REAL);
        CREATE INDEX IF NOT EXISTS local_header_trials ON trials(source,id) WHERE task IS NULL;
        CREATE TABLE IF NOT EXISTS roots(path TEXT PRIMARY KEY, kind TEXT);
        """)


def register(name, version, project, source, description, evidence, license_text, *, connection=None):
    with (st.db() if connection is None else nullcontext(connection)) as c:
        c.execute("UPDATE assets SET active=0 WHERE name=? AND project=?",(name,project))
        c.execute("INSERT OR REPLACE INTO assets VALUES(?,?,?,?,?,?,?,1,?)",
                  (name,version,project,source,description,json.dumps(evidence,ensure_ascii=False),
                   license_text,time.time()))


def activate(name, version, project):
    with st.db() as c:
        if not c.execute("SELECT 1 FROM assets WHERE name=? AND version=? AND project=?",
                         (name,version,project)).fetchone():
            raise ValueError("版本不存在")
        c.execute("UPDATE assets SET active=(version=?) WHERE name=? AND project=?",(version,name,project))


def code_text(raw):
    for enc in ("utf-8-sig","gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeError:
            continue
    return raw.decode("latin-1")


def pwm(raw):
    """Recognize the simple SPL single-output fixture; decline ambiguous mappings."""
    src=re.sub(r"/\*.*?\*/|//[^\n]*","",code_text(raw),flags=re.S)
    if re.search(r"^\s*#\s*(if|else|elif)",src,re.M):
        raise ValueError("条件编译需要单独核对")
    def one(pattern):
        values=set(re.findall(pattern,src))
        if len(values)!=1:
            raise ValueError("配置不唯一或不受支持")
        return values.pop()
    def number(field):
        token=one(r"\."+field+r"\s*=\s*([^;]+);")
        literal=re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+))?\s*",token)
        if not literal:
            raise ValueError("寄存器值需要求解")
        return int(literal[1])-int(literal[2] or 0)
    channel,timer=one(r"\bTIM_OC([1-4])Init\s*\(\s*(TIM\d+)\s*,")
    port=one(r"\bGPIO_Init\s*\(\s*GPIO([A-G])\s*,")
    pin=one(r"\.GPIO_Pin\s*=\s*GPIO_Pin_(\d+)\s*;")
    return dict(timer=timer,channel=int(channel),pin="P"+port+pin,arr=number("TIM_Period"),
                psc=number("TIM_Prescaler"))


def seed_pwm(sample, buildlog=None):
    init()
    source=Path(sample).resolve(strict=True)
    fields=pwm(source.read_bytes())
    expected={"timer":"TIM2","channel":1,"pin":"PA0","arr":99,"psc":719}
    if fields!=expected:
        raise ValueError("训练样本与人工冻结的配置不匹配")
    evidence={"verified":fields,"type":"source","limitations":"仅适用单路 STM32 SPL 字面量配置，未上板"}
    if buildlog:
        log=Path(buildlog)
        if "0 Error(s)" in code_text(log.read_bytes()) and (log.parent/"Objects"/"Project.axf").is_file():
            evidence.update(type="linked",build_log=str(log.resolve()),
                            artifact=str((log.parent/"Objects"/"Project.axf").resolve()))
    version=hashlib.sha256(Path(__file__).read_bytes()+source.read_bytes()).hexdigest()[:12]
    register("STM32 SPL PWM 配置核查",version,"*",str(source),
             "PWM TIM 定时器 占空比 引脚 GPIO 寄存器 arr psc；输入 PWM.c，输出活动通道和寄存器值。",
             evidence,"本机项目，分发许可未核实")
    return version


def search(query,project="",limit=5,items=None):
    if items is None:
        items=st.rows("SELECT * FROM assets WHERE active=1 AND (project='*' OR project=?)",(project,))
    else:
        items=[a for a in items if a["project"] in {"*",project}]
    words=set(re.findall(r"[a-zA-Z0-9_]{2,}|[\u3400-\u9fff]{2,}",query.lower()))
    def rank(asset):
        text=(asset["name"]+" "+asset["description"]).lower()
        score=sum(1 for word in words if word in text or (len(word)>2 and word[:2] in text))
        if asset["name"].startswith("准备路线 · "):
            from .prepare import LANES
            lane = asset["description"].split(maxsplit=1)[0]
            if lane in LANES:
                score += sum(1 for tag in LANES[lane][0].lower().split() if tag in query.lower())
        return score
    return sorted((a for a in items if rank(a)),key=rank,reverse=True)[:limit]


def context_for(task):
    if task["kind"] in {"bench_baseline","acceptance","improve","prepare","research_review"}:
        return ""
    from .bench import profiles_for
    matches=search(task["goal"],task.get("source_dir") or str(Path(task["cwd"]).resolve()),items=profiles_for(task["id"]))
    context=[]
    for asset in matches:
        payload={"name":asset["name"],"source":asset["source"],"description":asset["description"]}
        if asset["name"]=="STM32 SPL PWM 配置核查":
            candidates=[Path(task["cwd"])/v for v in ("PWM.c","Hardware/PWM.c")]
            file=next((f for f in candidates if f.is_file()),None)
            if file is not None:
                try:
                    payload["observed"]=pwm(file.read_bytes())
                    payload["input_sha256"]=hashlib.sha256(file.read_bytes()).hexdigest()
                except ValueError:
                    continue
        elif asset["name"]=="组件头文件索引" and (evidence:=json.loads(asset["evidence"])).get("method")=="local-c-prototypes":
            from . import header_index
            try:
                if header_index.snapshot(task["cwd"]).signature != evidence["signature"]:
                    continue
            except (OSError, ValueError):
                continue
            terms=set(re.findall(r"[A-Za-z_]\w*",task["goal"].lower()))
            matches={k:v for k,v in evidence["headers"].items() if k.lower() in terms}
            payload={"name":asset["name"],"headers":matches or evidence["headers"],"limits":evidence["limits"]}
        else:
            payload["evidence"]=asset["evidence"][:1800]
        context.append(payload)
        with st.db() as c:
            c.execute("INSERT OR IGNORE INTO hits VALUES(?,?,?,?)",
                      (task["id"],asset["name"],asset["version"],time.time()))
    return json.dumps(context,ensure_ascii=False) if context else ""


def inspect_project(path):
    root=ET.fromstring(path.read_bytes())
    device=root.findtext(".//Device","")
    target=root.findtext(".//TargetName","")
    files=[n.text for n in root.findall(".//FilePath") if n.text]
    if not device or not files or not target:
        raise ValueError("缺少设备、构建目标或工程文件")
    return {"device":device,"target":target,"files":len(files),"entry":path.name}


def permit(root,kind):
    path=Path(root).resolve(strict=True)
    if not path.is_dir() or kind not in {"keil","skills","projects"}:
        raise ValueError("不支持的项目根目录")
    with st.db() as c:
        c.execute("INSERT OR REPLACE INTO roots VALUES(?,?)",(str(path),kind))

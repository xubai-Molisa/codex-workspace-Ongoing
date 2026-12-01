"""Verified bibliographic records and source-located research claims."""
import hashlib
import html
import json
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from . import store as st

WORKFLOW = """研究工作按以下交付标准进行。定义问题、可用资源、基线、可验证的指标、反证条件和停止条件。
保存检索式与检索范围。优先出版方或作者原始材料。逐项区分元数据、摘要和全文；
报告重要主张的来源、章节或页码、实验条件和局限。区分原文事实、作者解释、自己的推断与假设。
主动找反例；结论冲突时保留双方条件。没有可用资源或可靠证据，标明尚不能验证。
result 包含问题、已核验的证据、可行性、最小实验与开放问题。"""


def init():
    with st.db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS papers(doi TEXT PRIMARY KEY,title TEXT,authors TEXT,year TEXT,
          venue TEXT,url TEXT,abstract TEXT,checked REAL);
        CREATE TABLE IF NOT EXISTS texts(id TEXT PRIMARY KEY,doi TEXT,locator TEXT,level TEXT,content TEXT);
        CREATE TABLE IF NOT EXISTS claims(id INTEGER PRIMARY KEY,topic TEXT,doi TEXT,text_id TEXT,
          locator TEXT,claim TEXT,quote TEXT,kind TEXT,stance TEXT,status TEXT,reason TEXT);
        CREATE TABLE IF NOT EXISTS searches(query TEXT,ts REAL,results TEXT);
        """)


def lookup(path):
    req=urllib.request.Request("https://api.crossref.org/works"+path,
               headers={"User-Agent":"CodexEngineeringWorkbench/1.0 (local research metadata)","Accept":"application/json"})
    try:
        with urllib.request.urlopen(req,timeout=15) as resp:
            payload=json.load(resp)
    except urllib.error.HTTPError as exc:
        if exc.code==404:
            raise ValueError("Crossref 无此条目") from exc
        raise
    return payload["message"]


def canonical(raw):
    doi=re.sub(r"^https?://(?:dx\.)?doi\.org/","",raw.strip(),flags=re.I).lower()
    if not re.fullmatch(r"10\.\d{4,9}/[^\s?#]+",doi):
        raise ValueError("DOI 格式无效")
    return doi


def discover(query):
    if not query.strip():raise ValueError("检索式不能为空")
    data=lookup("?"+urllib.parse.urlencode({"query.bibliographic":query,"rows":6}))
    found=[{"doi":p.get("DOI"),"title":(p.get("title") or [""])[0]} for p in data["items"]]
    with st.db() as c:
        c.execute("INSERT INTO searches VALUES(?,?,?)",(query,time.time(),json.dumps(found,ensure_ascii=False)))
    return found


def verify(raw,expected=""):
    doi=canonical(raw)
    p=lookup("/"+urllib.parse.quote(doi,safe=""))
    title=(p.get("title") or [""])[0]
    if not title or canonical(p.get("DOI",""))!=doi or (expected and norm(expected).casefold()!=norm(title).casefold()):
        raise ValueError("书目身份与预期不符")
    year=(p.get("issued",{}).get("date-parts") or [[]])[0]
    abstract=html.unescape(re.sub("<[^>]+>"," ",p.get("abstract","")))
    with st.db() as c:
        c.execute("INSERT OR REPLACE INTO papers VALUES(?,?,?,?,?,?,?,?)",
                  (doi,title,", ".join((a.get("given","")+" "+a.get("family",a.get("name",""))).strip()
                    for a in p.get("author",[])),str(year[0]) if year else "",
                   (p.get("container-title") or [""])[0],"https://doi.org/"+doi,abstract,time.time()))
    if abstract:
        source(doi,"Crossref / abstract","abstract",abstract)
    return st.rows("SELECT doi,title,authors,year,venue,url FROM papers WHERE doi=?",(doi,))[0]


def norm(text):
    return " ".join(text.split())


def source(doi,locator,level,content):
    doi=canonical(doi)
    if not st.rows("SELECT 1 FROM papers WHERE doi=?",(doi,)):
        raise ValueError("先核实文献身份")
    if level not in {"abstract","fulltext"} or not locator.strip() or not content.strip():
        raise ValueError("请提供来源位置、原文和访问级别")
    key=hashlib.sha256("\n".join((doi,locator,level,content)).encode()).hexdigest()
    with st.db() as c:
        c.execute("INSERT OR IGNORE INTO texts VALUES(?,?,?,?,?)",(key,doi,locator,level,content))
    return key


def claim(topic,text_id,statement,quote,kind,stance):
    if kind not in {"原文事实","作者解释","推断","假设"} or stance not in {"支持","反对","中性"}:
        raise ValueError("无效的主张类型或立场")
    found=st.rows("SELECT * FROM texts WHERE id=?",(text_id,))
    if not found or not all(v.strip() for v in (topic,statement,quote)):
        raise ValueError("缺少证据或主张")
    record=found[0]
    if norm(quote) not in norm(record["content"]):
        status,reason="rejected","引文未在指定材料中找到"
    elif record["level"]=="abstract":
        status,reason="abstract_only","仅有摘要，不支持全文实验细节"
    elif kind in {"推断","假设"}:
        status,reason="hypothesis","工作台推断，需独立验证"
    elif norm(statement)==norm(quote):
        status,reason="quoted","已定位逐字引文"
    else:
        status,reason="review","已定位引文，需核实是否支持该释义"
    with st.db() as c:
        ident=c.execute("INSERT INTO claims(topic,doi,text_id,locator,claim,quote,kind,stance,status,reason) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (topic,record["doi"],text_id,record["locator"],statement,quote,kind,stance,status,reason)).lastrowid
    return {"id":ident,"status":status,"reason":reason}


def review(ident,supported,reason):
    if not isinstance(supported, bool):
        raise ValueError("核对结论必须为布尔值")
    if not reason.strip():raise ValueError("请记录核对依据")
    with st.db() as c:
        if not c.execute("UPDATE claims SET status=?,reason=? WHERE id=? AND status='review'",
                ("reviewed" if supported else "rejected",reason,ident)).rowcount:
            raise ValueError("该主张不在待核对队列中")


def evidence(topic):
    entries=st.rows("SELECT topic,doi,locator,claim,quote,kind,stance,status,reason FROM claims WHERE topic=?",(topic,))
    sides={e["stance"] for e in entries if e["status"] in {"quoted","reviewed"}}
    return {"topic":topic,"conflict": {"支持","反对"}<=sides,"claims":entries}


def context_for(t):
    if t["kind"]!="research":
        return ""
    items=st.rows("SELECT DISTINCT topic FROM claims")
    relevant=[evidence(r["topic"]) for r in items if r["topic"] in t["goal"]]
    return WORKFLOW+"\n"+json.dumps(relevant,ensure_ascii=False)[:9000]

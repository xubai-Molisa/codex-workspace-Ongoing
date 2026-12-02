"""Check research handoffs against located article text or reviewed evidence."""
from html.parser import HTMLParser
import json
import re
import urllib.request

from . import research, store as st


TRACKS = {"prior", "baseline", "counter", "feasibility"}
INSTRUCTIONS = """研究任务的 result 请返回可解析的 JSON 文本。
字段 question、baseline、metric、falsifier、stop、pilot、coverage、conclusion 均填具体内容。
searches 为 [{track,query,where,outcome}]，分别实际执行 prior（已有工作）、baseline（基线或数据集）、
counter（反例或局限）、feasibility（复现或资源验证）。使用不同检索式，outcome 记录相关结果或未找到的原因。
resources 为 [{name,status,check}]，status 使用 ready、missing、unknown，check 写实际核验或缺什么。
claims 为 [{role,statement,qualification,...}]，role 使用 fact、inference、hypothesis。
fact 可使用已复核的数据库 claim_id（statement 必须与记录一致），或使用带版本的 arxiv、准确 title、
HTML 章节 section（如 S4.SS1）、quote（原文逐字短引文）。后一种 fact 的 statement 必须逐字等于 quote；
解释和扩展结论另列 inference，basis 填支撑它的 fact 序号（数组，从 1 开始），并写明样本、实验条件或边界。
引用无法复核时降低结论强度、列入待验证。
decision 可为 pilot、defer、insufficient。pilot 表示资源已核验，可以做最小实验，需至少一条可定位的全文事实。
searches 不可用时在 coverage 说明原因，留存现实可交付的结果。"""


class Article(HTMLParser):
    def __init__(self, section):
        super().__init__()
        self.target = section
        self.title = []
        self.excerpt = []
        self.in_title = False
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
        if tag == "section" and (self.depth or dict(attrs).get("id") == self.target):
            self.depth += 1
        if self.depth and tag in {"p", "h2", "h3", "li"}:
            self.excerpt.append(" ")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag == "section" and self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.depth:
            self.excerpt.append(data)


def fetch_article(ident):
    url = "https://arxiv.org/html/"+ident
    with urllib.request.urlopen(url, timeout=8) as response:
        if response.url != url:
            raise ValueError("原文跳转到其他版本或来源")
        data = response.read(5_000_001)
    if len(data) > 5_000_000:
        raise ValueError("原文超过校验大小")
    return data.decode("utf-8")


def nonempty(record, *keys):
    return isinstance(record, dict) and all(isinstance(record.get(key), str) and record[key].strip() for key in keys)


def audit(raw, fetch=fetch_article):
    try:
        brief = json.loads(raw)
    except (ValueError, TypeError):
        brief = {}
    if not nonempty(brief, "question", "baseline", "metric", "falsifier", "stop", "pilot", "coverage",
                    "decision", "conclusion") or brief["decision"] not in {"pilot","defer","insufficient"}:
        return {"passed": False, "issues": ["缺少研究问题、基线、可证伪实验或决策"], "facts": []}
    issues, facts, queries, tracks = [], [], set(), set()
    for log in brief.get("searches", []) if isinstance(brief.get("searches"), list) else []:
        if nonempty(log, "track", "query", "where", "outcome") and log["track"] in TRACKS:
            query = research.norm(log["query"]).casefold()
            if query not in queries:
                tracks.add(log["track"])
                queries.add(query)
    resources = brief.get("resources")
    if not isinstance(resources, list) or not resources or not all(
            nonempty(entry, "name", "status", "check") and entry["status"] in {"ready","missing","unknown"}
            for entry in resources):
        issues.append("缺少可核对的资源清单")
        resources = []
    claims = brief.get("claims")
    if not isinstance(claims, list) or len(claims) > 12:
        issues.append("主张需要用数组记录，最多 12 条")
        claims = []
    articles, located = {}, set()
    for number, claim in enumerate(claims, 1):
        if not nonempty(claim, "role", "statement", "qualification") or claim["role"] not in {
                "fact", "inference", "hypothesis"}:
            issues.append(f"主张 {number} 缺少类型、内容或适用条件")
        elif claim["role"] == "fact":
            try:
                facts.append(check_fact(claim, articles, fetch))
                located.add(number)
            except (ValueError, OSError) as exc:
                issues.append(f"主张 {number}：{exc}")
    for number, claim in enumerate(claims, 1):
        if isinstance(claim, dict) and claim.get("role") == "inference":
            basis = claim.get("basis")
            if not isinstance(basis, list) or not basis or not all(
                    type(ref) is int and ref in located for ref in basis):
                issues.append(f"主张 {number} 的推断缺少可定位的事实依据")
    missing_tracks = sorted(TRACKS-tracks)
    if brief["decision"] == "pilot":
        if not facts or missing_tracks or not resources or any(r["status"]!="ready" for r in resources):
            issues.append("开始实验前需补齐四类检索、全文事实和资源核验")
    return {"passed": not issues, "issues": issues, "facts": facts, "missing_tracks": missing_tracks,
            "decision": brief["decision"]}


def check_fact(claim, articles, fetch):
    if type(claim.get("claim_id")) is int:
        rows = st.rows("""SELECT doi,locator,claim FROM claims WHERE id=? AND status IN ('quoted','reviewed')""",
                       (claim["claim_id"],))
        if not rows or research.norm(rows[0]["claim"]) != research.norm(claim["statement"]):
            raise ValueError("数据库主张未通过语义复核或文字不一致")
        return {k: rows[0][k] for k in ("doi","locator")}
    if not nonempty(claim, "arxiv", "title", "section", "quote") or not re.fullmatch(
            r"\d{4}\.\d{4,5}v[1-9]\d*", claim["arxiv"]) or not re.fullmatch(
            r"S[1-9][0-9]*(?:\.[A-Za-z][\w.-]{0,90})?", claim["section"]):
        raise ValueError("缺少可定位的原文、明确版本或复核编号")
    quote = research.norm(claim["quote"])
    if not 4 <= len(quote.split()) <= 25 or research.norm(claim["statement"]) != quote:
        raise ValueError("全文事实须为可检查的短引文，转述另列为推断或接受独立复核")
    ident = claim["arxiv"]
    if ident not in articles:
        if len(articles) >= 6:
            raise ValueError("单份自动审查最多查询 6 篇不同原文")
        try:
            articles[ident] = fetch(ident)
        except (OSError, ValueError) as exc:
            articles[ident] = exc
    if isinstance(articles[ident], Exception):
        raise ValueError("原文暂不可访问") from articles[ident]
    page = Article(claim["section"])
    page.feed(articles[ident])
    title = research.norm("".join(page.title))
    if title.casefold() != research.norm(claim["title"]).casefold():
        raise ValueError("论文标题与指定版本不符")
    if quote not in research.norm("".join(page.excerpt)):
        raise ValueError("所引文字未在指定原文章节找到")
    return {"url":"https://arxiv.org/html/"+ident+"#"+claim["section"], "title":title}

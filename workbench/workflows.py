"""Select small, reusable execution routes before the first model turn."""
import json
from pathlib import Path
import re
import shutil
import subprocess

from . import capabilities, research, store as st


VERSION = 1
EXTENSION = re.compile(r"\b(?:mod|plugin|extension|add[- ]on|sdk|adapter|integration|webhook)s?\b|模组|插件|扩展|集成|对接", re.I)
ROUTES = {
    "delivery": (
        "先确认用户能看见的交付物和最低验收。快速找已有入口、版本、可复用的部件及失败记录。",
        "按工作成果分工。只有互不修改同一接口的调查、实现或验收才适合并行；小任务直接做。",
        "先打通一个最小可验收成果，再扩展。交付时记录实际跑过的检查、产物和未验证的条件。",
    ),
    "host-extension": (
        "先探针确认宿主、运行时、SDK、授权与版本，再查宿主或维护者的一手入口、许可证及可用示例。",
        "分工围绕宿主契约、共享适配层、独立功能和验收。先验证一个最小加载路径；下游功能复用同一入口与打包。",
        "宿主缺失时继续测独立逻辑和包结构，明确真实宿主编译、加载及交互的验证范围。",
    ),
    "research": (
        "先判断是否值得投入。明确目标、已有强基线、数据和运行权限、最小实验、衡量指标及失败/停止条件。",
        "分别检索既有方法、可用基线数据、反例与局限、复现实操。记录实际跑过的不同检索式、去向与未覆盖项。",
        "分开做综述和反证核对。逐条回到原文身份、版本和段落。把作者结论与工作台推断分开，按证据决定试跑、推迟或证据不足。",
    ),
}


def init():
    with st.db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS workflow_observations (
            route TEXT, lesson TEXT, domain TEXT, evidence TEXT, PRIMARY KEY(route,lesson,domain))""")
        c.execute("""CREATE TABLE IF NOT EXISTS workflow_candidates (
            task TEXT PRIMARY KEY, route TEXT, domain TEXT, lesson TEXT, evidence TEXT)""")


def collect(task):
    """Save a task's proposed lesson for review. Published lessons use a separate table."""
    if task["kind"] not in {"project", "research"} or task["state"] != "completed" or task["attached"]:
        return
    root = Path(task["cwd"]).resolve()
    try:
        note = (root/"workflow-observation.json").resolve(strict=True)
        if not note.is_relative_to(root) or not note.is_file() or note.stat().st_size > 4096:
            return
        data = json.loads(note.read_text("utf-8-sig"))
        if not isinstance(data, dict) or not all(isinstance(data.get(k), str) and data[k].strip()
                                                for k in ("domain", "lesson", "evidence")):
            return
        evidence = (root/data["evidence"]).resolve(strict=True)
        if (not 5 <= len(data["lesson"]) <= 360 or len(data["domain"]) > 80 or
                Path(data["evidence"]).is_absolute() or evidence == note or
                not evidence.is_relative_to(root) or not evidence.is_file() or evidence.stat().st_size == 0):
            return
    except (OSError, ValueError):
        return
    init()
    with st.db() as c:
        c.execute("INSERT OR IGNORE INTO workflow_candidates VALUES(?,?,?,?,?)",
                  (task["id"],route(task),data["domain"].strip(),data["lesson"].strip(),str(evidence)))


def record(route_name, domain, lesson, evidence_path):
    if route_name not in ROUTES or not domain.strip() or not 5 <= len(lesson) <= 360:
        raise ValueError("需要已知工作流、独立领域和简短的可复用经验")
    path = Path(evidence_path).resolve(strict=True)
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError("需要实际的验证记录")
    init()
    with st.db() as c:
        c.execute("INSERT OR REPLACE INTO workflow_observations VALUES(?,?,?,?)",
                  (route_name, lesson.strip(), domain.strip().casefold(), str(path)))


def learned(route_name):
    found = st.rows("SELECT lesson,domain,evidence FROM workflow_observations WHERE route=? ORDER BY lesson,domain",
                    (route_name,))
    observed = {}
    for item in found:
        path = Path(item["evidence"])
        if path.is_file():
            observed.setdefault(item["lesson"], set()).add((item["domain"], path))
    return [lesson for lesson, refs in observed.items()
            if len({domain for domain, _ in refs}) >= 2 and len({path for _, path in refs}) >= 2][:3]


def configured_mcp():
    exe = shutil.which("codex")
    if not exe:
        return []
    try:
        result = subprocess.run([exe, "mcp", "list", "--json"], capture_output=True,
                                timeout=4, check=True, encoding="utf-8")
        return [row["name"] for row in json.loads(result.stdout)
                if row.get("enabled") and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", row.get("name",""))]
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def route(task):
    if task["kind"] == "research":
        return "research"
    return "host-extension" if EXTENSION.search(task["goal"]) else "delivery"


def plan(task):
    name = route(task)
    tools = {"delivery": ("git", "rg", "python"), "host-extension": ("git", "rg", "dotnet", "node"),
             "research": ("python", "pdftotext")}[name]
    candidates = {
        "delivery": "项目内说明、已安装的工程 Skills、现有 CLI、项目知识库连接器",
        "host-extension": "宿主官方 SDK/模板、可用的 GitHub 连接器、发布文档与无副作用的加载测试",
        "research": "学术检索、出版方或作者原文、Crossref、官方数据集与复现仓库",
    }
    skills = st.rows("""SELECT a.name FROM assets a JOIN roots r ON r.kind='skills'
                       WHERE a.active=1 AND substr(a.source,1,length(r.path))=r.path""")
    known = {"delivery": {"code-doc-sync"}, "host-extension": {"diagnose", "code-doc-sync"},
             "research": set()}[name]
    return {"version": VERSION, "route": name, "steps": ROUTES[name],
            "local_tools": [tool for tool in tools if shutil.which(tool)],
            "skills_to_consider": sorted({r["name"] for r in skills} & known),
            "configured_mcp": configured_mcp(), "candidates": candidates[name],
            "learned": list(dict.fromkeys(learned(name)+([] if name=="delivery" else learned("delivery"))))[:3]}


def context_for(task):
    if task["kind"] == "desktop":
        return ""
    if task["kind"] not in {"project", "research"} or task.get("attached"):
        return capabilities.context_for(task)
    # A continued turn already has the route in the original conversation.
    if task.get("thread") and task.get("turn") and task.get("state") != "recovering":
        return ""
    selected = plan(task)
    with st.db() as c:
        encoded = json.dumps(selected, ensure_ascii=False)
        if not c.execute("SELECT 1 FROM events WHERE task=? AND name='workflow_selected'",
                         (task["id"],)).fetchone():
            st.log(c, task["id"], "workflow_selected", encoded)
    summary = "按目标调整以下工作流，优先复用已验证资源；先核实候选 Skill 或 MCP 当前可用及有权访问。\n"
    summary += json.dumps(selected, ensure_ascii=False)
    summary += ("\n若实际验收产生可迁移的工程经验，在工作区用 workflow-observation.json 记录"
                " domain、lesson、evidence（指向一份实际验收记录的相对路径）。这只进入候选，等待独立复核。")
    if task["kind"] == "research":
        from . import research_brief
        return summary+"\n"+research_brief.INSTRUCTIONS+"\n"+research.context_for(task)
    evidence = capabilities.context_for(task)
    if evidence:
        summary += "\n本项目或通用能力的匹配结果："+evidence
    return summary

"""Keep discovering reusable starting points, with a durable queue and source checks."""
import hashlib
import json
import logging
import os
from pathlib import PurePosixPath
import re
import subprocess
import time
from urllib import error, parse, request

from . import capabilities as cap, store as st


LANES = {
    "软件与集成": (
        "软件 API 网站 插件 集成 SDK CLI Web 服务 应用",
        ("本地应用从最小 API、测试与打包起步", "给陌生宿主做插件，验证入口和薄适配",
         "用现成模板做接口集成与最小契约测试"),
        "pallets/flask README.md、pypa/sampleproject README.md、astral-sh/uv README.md"),
    "数据与自动化": (
        "数据 表格 ETL SQL CSV Excel 统计 清洗 数据库 Pandas",
        ("从 CSV 和 Parquet 到可重复验证的数据分析", "核对脏数据、空值和行数保持",
         "适合快速取数与可审计数据转换的最小工作流"),
        "duckdb/duckdb README.md、pandas-dev/pandas README.md"),
    "科研与复现": (
        "科研 文献 论文 实验 假设 复现 DOI 基线 学术",
        ("从基线与反例到一份能重跑的实验资料包", "文献检索元数据与全文证据的边界",
         "固定依赖、数据和测量条件，重放一个最小科研实验"),
        "CrossRef/rest-api-doc README.md、jupyter-book/jupyter-book README.md、snakemake/snakemake README.md"),
    "硬件与嵌入式": (
        "硬件 嵌入式 固件 MCU STM32 RTOS 编译 板卡 仿真",
        ("从板卡型号到可重复的固件编译与仿真", "新器件先找厂商样例和驱动，验证接口边界",
         "固件调试时分开记录主机测试、模拟和实物验收"),
        "zephyrproject-rtos/zephyr README.rst、platformio/platformio-core README.rst"),
    "交互与创作": (
        "交互 游戏 模组 创作 图像 动画 UI 可视化 Godot mod",
        ("可交互原型的资源、反馈与最小体验验收", "扩展点查证与原型交互的回归检查",
         "把可替换图形、界面和行为逻辑拆成共享工作"),
        "godotengine/godot README.md、Alchyr/ModTemplate-StS2 README.md"),
    "文档与交付": (
        "文档 报告 图表 文稿 讲义 Word PDF Markdown LaTeX PPT",
        ("从结构化资料到可复现的文档和报告输出", "文档导出与渲染验收，核对字体和版面",
         "将同一份内容面向页面和打印分别验收"),
        "quarto-dev/quarto-cli README.md、jgm/pandoc README.md"),
    "运维与质量": (
        "运维 部署 构建 维护 测试 自动化 回归 环境 CI 依赖",
        ("隔离环境、复现构建和本地质量门槛", "用最小代表样例探测实际工具链并记录失败",
         "版本切换后的依赖和构建入口回归"),
        "astral-sh/uv README.md、pytest-dev/pytest README.rst"),
}
PENDING = ("queued", "running", "approval", "quota_wait", "retry_wait", "recovering")


def init():
    with st.db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS preparations(
            seq INTEGER PRIMARY KEY, task TEXT UNIQUE NOT NULL, lane TEXT NOT NULL,
            topic TEXT NOT NULL, phase INTEGER NOT NULL, created REAL NOT NULL,
            outcome TEXT, detail TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS preparation_sources(
            repo TEXT PRIMARY KEY, revision TEXT, license TEXT, checked REAL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS preparation_entries(
            repo TEXT, revision TEXT, path TEXT, PRIMARY KEY(repo,revision,path))""")


def schedule():
    init()
    if st.setting("idle_enabled", "1") != "1":
        return None
    with st.db() as c:
        c.execute("BEGIN IMMEDIATE")
        marks = ",".join("?" for _ in PENDING)
        if c.execute(f"SELECT 1 FROM tasks WHERE state IN ({marks}) LIMIT 1", PENDING).fetchone():
            return None
        last = c.execute("""SELECT t.state,t.updated,t.turn FROM preparations p JOIN tasks t ON t.id=p.task
                          ORDER BY p.seq DESC LIMIT 1""").fetchone()
        if last and last["state"] in {"needs_user","failed"} and not last["turn"] and time.time()-last["updated"]<60:
            # A failed launch (for example, login or connectivity) must not spin the queue.
            return None
        latest = {r["lane"]:r["last"] for r in c.execute(
            "SELECT lane,MAX(seq) last FROM preparations GROUP BY lane")}
        lane = min(LANES, key=lambda name: latest.get(name, 0))
        _, topics, seeds = LANES[lane]
        num = c.execute("SELECT COUNT(*) FROM preparations WHERE lane=?", (lane,)).fetchone()[0]
        topic = topics[num % len(topics)]
        phase = num // len(topics)
        prior = c.execute("""SELECT detail FROM preparations WHERE lane=? AND topic=? AND outcome='checked'
                            ORDER BY seq DESC LIMIT 1""", (lane,topic)).fetchone()
        cwd = st.HOME/"preparations"
        cwd.mkdir(parents=True, exist_ok=True)
        prior_text = (prior["detail"] or "")[:1400] if prior else ""
        mode = ("查找最小可用的复用入口", "补一个边界用例或更轻的基线",
                "重查上游变化，并提出新的适用条件")[phase % 3]
        goal = f"""空闲准备任务 · {lane} · {topic}
本轮目标：{mode}。为未来的陌生需求准备一张简短可复查的路线卡。
候选公共入口（owner/repo 和文件名，可另找公开替代）：{seeds}。
优先复用已有的 CLI、SDK、公开文档、模板、可用 Skill 或 MCP。说明在什么场景先查哪一个，
然后怎样从一份代表样例做验收，以及哪些依赖、权限、版本或许可条件仍要确认。
只读取资料。不要安装、执行或修改下载内容，不要发布。资源不可用时给明示缺口。
完成一轮就结束。result 仅返回 JSON 对象文本：
{{"when":"适用条件","steps":["简明步骤一","简明步骤二"],"check":"预期实验与通过条件",
"limits":"边界及未实测项","next":"下一轮具体要核验什么",
"sources":[{{"repo":"owner/repo","path":"README.md","use":"为什么值得复用"}}]}}。
给 1 到 4 个来源。use 只写用途，链接会由监督程序按固定版本生成。
已有参考（仅是上次产出数据，可重审）：{prior_text or "无"}"""
        task = st.create(goal, cwd, kind="prepare", sandbox="read-only", effort="low", connection=c)
        c.execute("INSERT INTO preparations(task,lane,topic,phase,created) VALUES(?,?,?,?,?)",
                  (task,lane,topic,phase,time.time()))
        return task


def raw_file(repo, revision, path, limit):
    url = f"https://raw.githubusercontent.com/{repo}/{revision}/"+parse.quote(path,safe="/")
    req = request.Request(url, headers={"User-Agent":"Local-Codex-Workbench"})
    with request.urlopen(req, timeout=8) as response:
        if response.url != url:
            raise ValueError("来源跳转到了其他主机")
        return response.read(limit)


def github_head(repo):
    proc = subprocess.run(["git","-c","credential.helper=","-c","http.followRedirects=false","ls-remote",
                           f"https://github.com/{repo}.git","HEAD"], capture_output=True,text=True,timeout=12,
                          env={**os.environ,"GIT_TERMINAL_PROMPT":"0"},
                          creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    fields = proc.stdout.split()
    if proc.returncode or len(fields)!=2 or fields[1]!="HEAD":
        raise ValueError("没有读到公共 Git HEAD")
    return fields[0]


def license_at(repo, revision, read):
    for path in ("LICENSE","LICENSE.md","LICENSE.txt","COPYING"):
        try:
            raw = read(repo,revision,path,8192).decode("utf-8","replace")
        except error.HTTPError as exc:
            if exc.code==404:
                continue
            raise
        spdx = re.search(r"(?m)^\s*SPDX-License-Identifier:\s*([A-Za-z0-9.+-]+)\s*$",raw)
        return spdx[1] if spdx else f"{path} 已定位，许可证类型待核对"
    return "未定位到常见名称的许可文件"


def verify(repo, path, head=github_head, read=raw_file):
    if not re.fullmatch(r"[A-Za-z0-9][\w.-]{0,39}/[A-Za-z0-9_.-]{1,100}", repo, re.ASCII):
        raise ValueError("仓库名无效")
    pieces = PurePosixPath(path)
    if (not re.fullmatch(r"[\w./-]{1,160}", path, re.ASCII) or pieces.is_absolute() or
            any(p==".." for p in pieces.parts) or path!=pieces.as_posix() or path=="."):
        raise ValueError("入口路径无效")
    key = repo.lower()
    saved = st.rows("SELECT revision,license FROM preparation_sources WHERE repo=? AND checked>?",
                    (key,time.time()-21600))
    if saved:
        latest = saved[0]["revision"]
        license_id = saved[0]["license"]
    else:
        latest = head(repo)
        if not re.fullmatch(r"[a-f0-9]{40}",latest):
            raise ValueError("未取得可固定的源码版本")
        license_id = license_at(repo,latest,read)
        with st.db() as c:
            c.execute("INSERT OR REPLACE INTO preparation_sources VALUES(?,?,?,?)",
                      (key,latest,license_id,time.time()))
    if not st.rows("SELECT 1 FROM preparation_entries WHERE repo=? AND revision=? AND path=?", (key,latest,path)):
        if not read(repo,latest,path,1):
            raise ValueError("版本中的入口文件没有内容")
        with st.db() as c:
            c.execute("INSERT OR IGNORE INTO preparation_entries VALUES(?,?,?)", (key,latest,path))
    return {"url":f"https://github.com/{repo}/blob/{latest}/{path}","license":license_id}


def validated(raw, source_check):
    recipe = json.loads(raw)
    fields = {"when": 220, "check": 320, "limits": 280, "next": 220}
    def short(value, limit):
        return isinstance(value,str) and 0 < len(value.strip()) <= limit
    if not isinstance(recipe,dict) or not all(short(recipe.get(k),n) for k,n in fields.items()):
        raise ValueError("交付缺少适用条件、验收、限制或下一轮问题")
    steps, sources = recipe.get("steps"), recipe.get("sources")
    if not isinstance(steps,list) or not 2<=len(steps)<=4 or not all(short(s,220) for s in steps):
        raise ValueError("需要 2 到 4 条可复用步骤")
    if not isinstance(sources,list) or not 1<=len(sources)<=4:
        raise ValueError("需要一到四个可核对的公开入口")
    checked, unverified = [], []
    for src in sources:
        if not isinstance(src,dict) or not all(short(src.get(k),160) for k in ("repo","path")) or not short(src.get("use"),800):
            raise ValueError("来源缺少仓库、路径或用途")
        use = re.sub(r"\[[^\]]*\]\(https?://[^)]+\)|https?://\S+", "", src["use"]).strip(" ·")[:180]
        try:
            checked.append({**source_check(src["repo"],src["path"]),"use":use})
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            unverified.append({"entry":src["repo"]+"/"+src["path"],"reason":st.clean(exc)[:150]})
    if not checked:
        raise ValueError("所有候选入口均未核对通过："+json.dumps(unverified,ensure_ascii=False)[:400])
    return {**{k:recipe[k] for k in fields},"steps":steps,"sources":checked,"unverified":unverified,
            "verified":"已回读固定版本的入口，记录许可材料。适用性、本地运行和许可条款仍须核对。"}


def settle(source_check=verify):
    for row in st.rows("""SELECT p.*,t.result,t.state,t.error FROM preparations p JOIN tasks t ON t.id=p.task
                        WHERE p.outcome IS NULL AND t.state IN ('completed','failed','cancelled','needs_user')"""):
        try:
            if row["state"]!="completed":
                raise ValueError(row["error"] or row["state"])
            evidence = validated(row["result"],source_check)
            encoded = json.dumps(evidence,ensure_ascii=False)
            version = hashlib.sha256(encoded.encode()).hexdigest()[:12]
            outcome, detail = "checked", encoded
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
            outcome, detail = "pending_review", st.clean(exc)[:600]
        with st.db() as c:
            changed = c.execute("UPDATE preparations SET outcome=?,detail=? WHERE task=? AND outcome IS NULL",
                                (outcome,detail,row["task"])).rowcount
            if changed and outcome=="checked":
                cap.register("准备路线 · "+row["topic"],version,"*",evidence["sources"][0]["url"],
                             row["lane"]+" "+LANES[row["lane"]][0]+" "+evidence["when"],
                             evidence,"入口许可见固定版本记录。按项目核对复用条款。",connection=c)


def maintain():
    while st.setting("stop")!="1":
        try:
            settle()
        except Exception:
            logging.exception("准备路线来源核对失败")
        time.sleep(3)


def overview():
    recent = st.rows("""SELECT p.seq,p.task,p.lane,p.topic,p.outcome,t.state,t.wake,t.resumes,t.error,
                    (SELECT COUNT(*) FROM usage WHERE task=t.id) turns,
                    (SELECT SUM(tokens) FROM usage WHERE task=t.id) tokens
                    FROM preparations p JOIN tasks t ON t.id=p.task ORDER BY p.seq DESC LIMIT 12""")
    return {"lanes":list(LANES),"recent":recent}

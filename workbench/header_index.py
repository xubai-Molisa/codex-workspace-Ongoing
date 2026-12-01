"""Project-local lookup of simple C prototypes used by User/main.c. Never run project code."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import time

from . import capabilities as cap, store as st


NAME = "组件头文件索引"
LIMITS = "仅定位源码中的普通 C 函数声明。条件编译、链接和硬件行为需另行检查。"
_LEXICAL = re.compile(r"""/\*.*?(?:\*/|\Z)|//[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'""", re.S)
_IDENT = r"[A-Za-z_]\w*"
_PROTOTYPE = re.compile(
    rf"(?:{_IDENT}\s+)+(?:\*+\s*)?({_IDENT})\s*\([^();{{}}#]*\)", re.ASCII)


@dataclass
class Snapshot:
    main: bytes
    headers: dict
    signature: str


def snapshot(project):
    project = Path(project).resolve()
    def read(path, limit):
        if not path.resolve(strict=True).is_relative_to(project) or not path.is_file():
            raise ValueError("源码超出本工程范围")
        with path.open("rb") as f:
            raw = f.read(limit+1)
        if len(raw) > limit:
            raise ValueError("源码超出索引大小范围")
        return raw

    main = read(project/"User"/"main.c", 2_000_000)
    hardware = project/"Hardware"
    if not hardware.resolve().is_relative_to(project):
        raise ValueError("头文件目录超出本工程范围")
    headers = {p.name: read(p, 2_000_000) for p in sorted(hardware.glob("*.h"))}
    digest = hashlib.sha256(b"c-prototypes-v1\0")
    for name, raw in [("User/main.c", main), *headers.items()]:
        digest.update(name.encode("utf-8")+b"\0"+len(raw).to_bytes(8, "big"))
        digest.update(raw)
    return Snapshot(main, headers, digest.hexdigest())


def code(raw):
    # C line splicing precedes comment removal. Keep line breaks inside block comments.
    src = cap.code_text(raw).replace("\r\n", "\n").replace("\r", "\n").replace("\\\n", "")
    src = _LEXICAL.sub(lambda m: " "+"\n"*m[0].count("\n"), src)
    return re.sub(r"^[ \t]*#[^\n]*", "", src, flags=re.M)


def lookup(sample):
    called = set(re.findall(rf"\b({_IDENT})\s*\(", code(sample.main), re.ASCII))
    locations = {}
    for name, raw in sample.headers.items():
        depth = 0
        parts = iter(re.split(r"([;；{}])", code(raw)))
        for statement, end in zip(parts, parts):
            if end == "{":
                depth += 1
            elif end == "}":
                depth = max(depth-1, 0)
            elif end == ";" and depth == 0:
                statement = statement.strip()
                match = _PROTOTYPE.fullmatch(statement)
                if match and not statement.startswith("typedef ") and match[1] in called:
                    locations.setdefault(match[1], set()).add(name)
    return {symbol: next(iter(paths)) for symbol, paths in sorted(locations.items()) if len(paths) == 1}


def refresh(project, sample):
    """Compare, publish and journal one input version atomically. Keep prior evaluations."""
    source = str(project)
    previous = """SELECT signature FROM trials WHERE task IS NULL AND source=? ORDER BY id DESC LIMIT 1"""
    rows = st.rows(previous, (source,))
    if rows and rows[0]["signature"] == sample.signature:
        return False
    if not sample.headers and not rows and not st.rows(
            "SELECT 1 FROM assets WHERE name=? AND project=?", (NAME, source)):
        return False
    headers = lookup(sample)
    input_bytes = sum(map(len, sample.headers.values()))
    lookup_bytes = len(json.dumps(headers, ensure_ascii=False).encode())
    evidence = dict(headers=headers, input_bytes=input_bytes, lookup_bytes=lookup_bytes,
                    method="local-c-prototypes", signature=sample.signature, limits=LIMITS)
    with st.db() as c:
        c.execute("BEGIN IMMEDIATE")
        last = c.execute(previous, (source,)).fetchone()
        if last and last["signature"] == sample.signature:
            return False
        if headers and lookup_bytes < input_bytes:
            cap.register(NAME, sample.signature[:12], source, source,
                         "定位本工程 API 函数 所在头文件 "+" ".join(headers), evidence,
                         "本机项目，分发许可未核实", connection=c)
            status = "accepted"
        else:
            evidence["reason"] = "没有可缩短查找过程的唯一声明映射"
            status = "rejected"
            c.execute("UPDATE assets SET active=0 WHERE name=? AND project=?", (NAME, source))
        c.execute("""INSERT INTO trials(source,signature,hypothesis,status,evidence,created)
                     VALUES(?,?,?,?,?,?)""", (source, sample.signature, "本地扫描源码定位组件声明",
                     status, json.dumps(evidence, ensure_ascii=False), time.time()))
    return True


def scan():
    for row in st.rows("SELECT path FROM roots WHERE kind='keil' ORDER BY path"):
        base = Path(row["path"]).resolve()
        for entry in sorted(base.glob("*/User/main.c")):
            project = entry.parent.parent.resolve()
            if not project.is_relative_to(base):
                continue
            try:
                sample = snapshot(project)
            except (OSError, ValueError):
                continue
            refresh(project, sample)

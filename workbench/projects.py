"""Materialize project jobs away from the user's original files."""
import os
from pathlib import Path
import shutil
import subprocess
import uuid

from . import store as st


def submit(goal, source, kind="project",model="",effort="",sandbox="workspace-write"):
    if not goal.strip():
        raise ValueError("请填写需求与验收条件")
    dest=st.HOME/"jobs"/uuid.uuid4().hex[:16]
    if not source:
        dest.mkdir(parents=True)
        task=st.create(goal,dest,kind=kind,model=model,effort=effort,sandbox=sandbox)
        st.note(task,"workspace","新任务工作目录 · "+str(dest))
        return task
    original=Path(source).resolve(strict=True)
    if not original.is_dir() or original==Path(original.anchor) or original==Path.home():
        raise ValueError("请指定具体项目目录")
    dest.parent.mkdir(parents=True,exist_ok=True)
    git=["git","-c","core.hooksPath=NUL" if os.name=="nt" else "core.hooksPath=/dev/null","-C",str(original)]
    def read(*args):
        return subprocess.run([*git,*args],capture_output=True,text=True,errors="replace",timeout=15)
    head=read("rev-parse","--show-toplevel")
    mode="project copy"
    branch=""
    if (head.returncode==0 and Path(head.stdout.strip()).resolve()==original and
            read("rev-parse","--verify","HEAD").returncode==0 and not read("status","--porcelain").stdout.strip()):
        subprocess.run([*git,"worktree","add","--detach",str(dest),"HEAD"],capture_output=True,check=True,timeout=120)
        mode="detached worktree"
        branch=read("rev-parse","HEAD").stdout.strip()
    else:
        def ignore(path,names):
            skipped=set()
            for name in names:
                p=Path(path)/name
                if (name in {".git",".workbench","__pycache__",".venv","node_modules"}
                    or p.is_symlink() or (hasattr(p,"is_junction") and p.is_junction())
                    or p.resolve()==st.HOME or p.resolve()==dest):
                    skipped.add(name)
            return skipped
        shutil.copytree(original,dest,ignore=ignore)
    task=st.create(goal,dest,kind=kind,branch=branch,model=model,effort=effort,sandbox=sandbox)
    st.update(task,source_dir=str(original))
    st.note(task,"workspace",mode+" · "+str(dest))
    return task

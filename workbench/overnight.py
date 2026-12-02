"""Request that Windows stays awake for unattended jobs while respecting explicit user sleep."""
import ctypes
import os
import subprocess
import sys
import time

from . import store as st


def keep_awake(enabled,key="awake"):
    if os.name!="nt":
        return
    # This thread owns the request. No power plan, lock screen or display settings are changed.
    flags=0x80000000 | (1 if enabled else 0)
    success=ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint32(flags))
    st.configure(key,("active" if enabled else "off") if success else "unavailable")


def sync_wake(enabled=True):
    """Keep a single native wake alarm at the earliest persisted reset deadline."""
    if os.name!="nt" or st.HOME!=(st.ROOT/".workbench").resolve():return
    now=time.time()
    waiting=st.rows("SELECT MIN(wake) target FROM tasks WHERE state='quota_wait' AND wake>?",(now+5,))
    target=int(waiting[0]["target"] or 0) if enabled else 0
    with st.db() as c:
        c.execute("BEGIN IMMEDIATE")
        values=dict(c.execute("SELECT key,value FROM settings WHERE key IN ('wake_alarm','alarm_lease','wake_alarm_fired')"))
        old=int(values.get("wake_alarm","0"))
        if old==target or float(values.get("alarm_lease","0"))>now:return
        # Do not disarm a trigger racing its own callback at the reset boundary.
        if enabled and now-45<old<=now+5 and float(values.get("wake_alarm_fired","0"))<old:return
        c.execute("INSERT OR REPLACE INTO settings VALUES('alarm_lease',?)",(str(now+45),))
    command=["powershell","-NoProfile","-ExecutionPolicy","RemoteSigned","-File",str(st.ROOT/"wake.ps1"),"-Action","arm" if target else "clear",
             "-Interpreter",sys.executable,"-At",str(target)]
    try:
        proc=subprocess.run(command,capture_output=True,timeout=30,
                            creationflags=subprocess.CREATE_NO_WINDOW)
        if proc.returncode:
            raise OSError(proc.stderr.decode("mbcs",errors="replace")[:500])
        st.configure("wake_alarm",target)
        st.configure("wake_alarm_error","")
        st.configure("alarm_lease",0)
    except (OSError,subprocess.TimeoutExpired) as exc:
        st.configure("wake_alarm_error",st.clean(exc))
        st.note(None,"wake_alarm_error",exc)


def wake_check(test=False):
    st.configure("wake_test_fired" if test else "wake_alarm_fired",time.time())
    if test or st.setting("service_enabled","1")!="1" or st.setting("stop")=="1":return
    from .engine import lock,quota
    from .rpc import Codex,ProtocolError
    try:
        with lock():pass
    except OSError:
        pass
    else:
        subprocess.run(["schtasks","/Run","/TN","CodexEngineeringWorkbench"],capture_output=True,timeout=20)
    if st.rows("SELECT 1 FROM tasks WHERE state='quota_wait' LIMIT 1"):
        try:
            with Codex() as client:quota(client)
            st.note(None,"native_quota_probe","Windows 定时器已复查官方窗口")
        except (OSError,ProtocolError) as exc:
            st.note(None,"native_quota_probe_error",exc)


def guard(interval=15):
    """A second Windows task can restart a crashed scheduler; it never starts a model turn."""
    from .engine import lock
    from .desktop import init,WatchPoller
    st.init()
    init()
    watcher=WatchPoller()
    active=None
    last_start=0
    try:
        while True:
            enabled=st.setting("service_enabled","1")=="1" and st.setting("stop")!="1"
            wanted=enabled and st.setting("keep_awake","1")=="1"
            if active!=wanted:
                keep_awake(wanted,"guardian_awake")
                active=wanted
            st.configure("guardian_seen",time.time())
            sync_wake(enabled)
            if enabled:watcher.poll()
            if enabled and time.monotonic()-last_start>=60:
                try:
                    with lock():pass
                except OSError:
                    pass
                else:
                    proc=subprocess.run(["schtasks","/Run","/TN","CodexEngineeringWorkbench"],
                             capture_output=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),timeout=20)
                    st.note(None,"guardian_restart",f"schtasks exit {proc.returncode}")
                    last_start=time.monotonic()
            time.sleep(interval)
    finally:
        keep_awake(False,"guardian_awake")


def reload_on_boundary():
    """Deploy local source changes after the current foreground turn completes."""
    while True:
        with st.db() as c:
            c.execute("BEGIN IMMEDIATE")
            busy=c.execute("""SELECT 1 FROM tasks WHERE state IN ('running','approval') AND
                kind NOT IN ('improve','replay','prepare') LIMIT 1""").fetchone()
            if not busy:
                c.execute("INSERT OR REPLACE INTO settings VALUES('stop','1')")
                break
        time.sleep(.4)
    deadline=time.monotonic()+100
    while st.setting("pid") and time.monotonic()<deadline:
        time.sleep(.3)
    if st.setting("pid"):raise TimeoutError("后台还未安全退出，保留原工作现场")
    # The scheduler can remain Running for a moment after SQLite has recorded shutdown.
    time.sleep(1.5)
    st.configure("service_enabled","1")
    st.configure("stop","0")
    subprocess.run(["schtasks","/Run","/TN","CodexEngineeringWorkbench"],check=True)
    deadline=time.monotonic()+30
    while not st.setting("pid") and time.monotonic()<deadline:time.sleep(.3)
    if not st.setting("pid"):raise TimeoutError("等待后台启动")
    print("Supervisor PID",st.setting("pid"))

"""Arm a short injected wait in the live queue. The scheduler alone sends the second turn."""
import hashlib
import json
from pathlib import Path
import secrets
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from workbench import store as st


def arm(seconds=45):
    key="live_wake_canary"
    task=st.setting(key)
    if task and st.setting(key+"_wake"):return task
    if not task:
        mark="night-"+secrets.token_hex(8)
        task=st.create("不调用工具。记住这段随机标记："+mark+"。result 只输出标记，status 为 completed。",
                       st.ROOT,kind="acceptance",sandbox="read-only",effort="low")
        st.configure(key,task)
        st.configure(key+"_digest",hashlib.sha256(mark.encode()).hexdigest())
    deadline=time.time()+300
    while time.time()<deadline:
        t=st.get(task)
        if t["state"]=="completed":
            if hashlib.sha256(t["result"].strip().encode()).hexdigest()!=st.setting(key+"_digest"):
                raise ValueError("第一轮标记不匹配")
            wake=time.time()+seconds
            st.configure(key+"_thread",t["thread"])
            st.configure(key+"_wake",wake)
            st.update(task,"quota_wait",wake=wake,checkpoint="",result="",
                goal="不调用工具。从上一轮对话找回随机标记。在 result 逐字返回标记，并完成。",
                error="验收注入的短等待，保持官方额度不变")
            st.note(task,"injected_wait","部署验收；真实任务调度，额度等待为模拟。")
            return task
        if t["state"] in {"failed","needs_user","cancelled"}:
            raise RuntimeError(t["error"])
        time.sleep(.5)
    raise TimeoutError("第一轮仍在队列或等待额度，保留状态")


def verify():
    key="live_wake_canary"
    t=st.get(st.setting(key))
    success=t["state"]=="completed" and t["resumes"]>=1 and t["thread"]==st.setting(key+"_thread") and (
        hashlib.sha256(t["result"].strip().encode()).hexdigest()==st.setting(key+"_digest"))
    return dict(passed=success,state=t["state"],task=t["id"],thread=t["thread"],
                wake=st.setting(key+"_wake"),resumed=t["resumes"])


if __name__=="__main__":
    st.init()
    if sys.argv[1:]==["verify"]:
        result=verify()
        print(json.dumps(result))
        sys.exit(0 if result["passed"] else 1)
    print(arm())

import threading
from . import agenda, capabilities, engine, improve, research, store as st
from .web import web


def serve():
    if st.setting("service_enabled","1")!="1":
        return
    def ready():
        capabilities.init()
        research.init()
        agenda.reconcile()
        threading.Thread(target=web,name="local-ui",daemon=True).start()
    engine.serve(improve.idle,lambda t: research.context_for(t) or capabilities.context_for(t),on_ready=ready)

import threading
from . import agenda, capabilities, chat_cleanup, engine, improve, prepare, research, store as st, workflows
from .web import web


def serve():
    if st.setting("service_enabled","1")!="1":
        return
    def ready():
        capabilities.init()
        research.init()
        workflows.init()
        prepare.init()
        agenda.reconcile()
        threading.Thread(target=web,name="local-ui",daemon=True).start()
        threading.Thread(target=chat_cleanup.maintain,name="chat-cleanup",daemon=True).start()
        threading.Thread(target=prepare.maintain,name="preparation-checks",daemon=True).start()
    engine.serve(improve.idle,workflows.context_for,on_ready=ready)

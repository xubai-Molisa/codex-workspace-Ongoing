import threading
from . import capabilities, engine, improve, research
from .web import web


def serve():
    capabilities.init()
    research.init()
    threading.Thread(target=web,name="local-ui",daemon=True).start()
    engine.serve(improve.idle,lambda t: research.context_for(t) or capabilities.context_for(t))

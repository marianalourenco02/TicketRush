import os, glob
from prometheus_client import multiprocess

def on_starting(server):
    d = os.environ["PROMETHEUS_MULTIPROC_DIR"]
    os.makedirs(d, exist_ok=True)
    for f in glob.glob(d + "/*.db"):
        os.remove(f)

def child_exit(server, worker):
    multiprocess.mark_process_dead(worker.pid)
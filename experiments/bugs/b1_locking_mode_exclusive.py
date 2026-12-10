"""B1: `PRAGMA locking_mode = EXCLUSIVE` is accepted, after which the next write
makes every node abort with "database is locked" (FatalError in the FSM).

Found by the SQLancer baseline (crash oracle). Minimal reproduction on a fresh
3-node cluster; also checks whether the nodes can be restarted afterwards.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from rqfuzz.client import Client
from rqfuzz.cluster import Cluster

c = Cluster(Path("/Volumes/rqram/b1"), size=3, coverage=False, base_port=4891)
c.start()
L = Client(c.leader().url, timeout=15)
print("1 CREATE :", L.execute(["CREATE TABLE t(a)"]).body)
print("2 PRAGMA :", L.execute(["PRAGMA locking_mode = EXCLUSIVE"]).body)
t = time.time()
r = L.execute(["INSERT INTO t VALUES(1)"])
print(f"3 INSERT : status={r.status} after {time.time() - t:.1f}s {r.body}")
time.sleep(2)
for n in c.nodes:
    fatal = [l for l in n.log_path.read_text().splitlines() if "fatal error" in l]
    print(f"  {n.node_id}: alive={n.alive()}  {fatal[-1][20:] if fatal else ''}")

print("restart all nodes (no data wiped):")
for n in c.nodes:
    c.stop_node(n)
    c._spawn(n, join=n.idx != 1)
time.sleep(10)
for n in c.nodes:
    fatal = [l for l in n.log_path.read_text().splitlines() if "fatal error" in l]
    print(f"  {n.node_id}: alive={n.alive()}  fatal lines in log={len(fatal)}")
c.stop()

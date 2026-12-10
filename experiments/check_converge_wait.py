"""Why rqfuzz reported replica divergences right after a node restart.

The replica-consistency oracle waits until every node has "caught up" and then
reads each node with level=none. It used to wait on /status raft.applied_index.
hashicorp/raft advances that index when it hands log entries to the FSM
goroutine, not when rqlite has applied them to SQLite, so a node that is
replaying its log after a restart reports the leader's index while its database
is still behind. The fix (rqfuzz/cluster.py) also waits on store.fsm_index.

This script writes 3000 rows, then kills and restarts a follower 10 times and
reads it right after Cluster.wait_converged() returns.

usage: python experiments/check_converge_wait.py          # current wait (fsm_index)
       python experiments/check_converge_wait.py old      # old wait (raft.applied_index only)
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from rqfuzz.client import Client  # noqa: E402
from rqfuzz.cluster import Cluster  # noqa: E402

if len(sys.argv) > 1 and sys.argv[1] == "old":
    Cluster.fsm_index = lambda self, node: 0  # disables the fsm_index condition

N, RESTARTS = 3000, 10
base = Path("/Volumes/rqram") if Path("/Volumes/rqram").is_dir() else ROOT / "runs"
# no snapshots, so a restarted node replays the whole log
c = Cluster(base / "check-converge-wait", size=3, coverage=False, base_port=4911,
            extra_args=["-raft-snap", "100000", "-raft-snap-int", "1h"])
c.start()
stale = 0
try:
    L = Client(c.leader().url, timeout=30)
    L.execute(["CREATE TABLE t(id INTEGER PRIMARY KEY, v TEXT)"])
    for k in range(N):
        L.execute([f"INSERT INTO t(v) VALUES ('{k:06d}')"])
    for it in range(RESTARTS):
        leader = c.leader()
        f = [n for n in c.nodes if n is not leader][it % 2]
        c.stop_node(f, graceful=False)
        c._spawn(f, join=True)
        c.wait_ready(f)
        ok = c.wait_converged(20)
        r = c.session.get(f.url + "/db/query", params={"q": "SELECT count(*) FROM t", "level": "none"}).json()
        res = r["results"][0]
        rows = res["values"][0][0] if "values" in res else res.get("error")
        print(f"restart {it}: wait_converged={ok}  rows on restarted node={rows}")
        stale += rows != N
finally:
    c.stop()
print(f"stale reads right after wait_converged: {stale}/{RESTARTS}")

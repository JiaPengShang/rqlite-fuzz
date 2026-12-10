"""Targeted check of the rqfuzz findings "divergence after fault": after a node is
killed (SIGKILL) and restarted, or re-joined with an empty data directory, one
replica held the tables of an earlier episode although its applied index had
caught up with the leader.

Each iteration mimics one fuzzer episode with plain deterministic SQL only:
reset (DROP every table through Raft) -> create a new table -> enough single-row
writes to cross the snapshot threshold -> one fault -> more writes -> compare
every replica (level=none) after all nodes reached the leader's applied index.

usage: python experiments/probe_fault_stale.py [ITERATIONS] [SEED]

Result (2026-12-09): 0 divergences in 24 + 53 iterations. The divergences seen in
the campaigns were traced to the oracle itself: it waited on raft.applied_index,
which runs ahead of SQLite on a node replaying its log; see
experiments/check_converge_wait.py and Cluster.wait_converged().
"""
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from rqfuzz.client import Client  # noqa: E402
from rqfuzz.cluster import Cluster  # noqa: E402
from rqfuzz.oracles import check_consistency, reset_database  # noqa: E402

ITER = int(sys.argv[1]) if len(sys.argv) > 1 else 20
rng = random.Random(int(sys.argv[2]) if len(sys.argv) > 2 else 1)
base = Path("/Volumes/rqram") if Path("/Volumes/rqram").is_dir() else ROOT / "runs"
c = Cluster(base / "probe-fault-stale", size=3, coverage=False, base_port=4895,
            extra_args=["-raft-snap", "128", "-raft-snap-int", "2s"])
c.start()


def writes(table: str, n: int) -> None:
    L = Client(c.leader().url, timeout=15)
    for k in range(n):
        r = L.execute([f"INSERT INTO {table}(v, w) VALUES ({k}, 'w{k}')"])
        if r.status != 200:
            print("   write failed:", r.status, r.body)
            return


def fault(kind: str) -> str:
    leader = c.leader()
    followers = [n for n in c.nodes if n.alive() and n is not leader]
    if kind == "snapshot":
        Client(leader.url).raw("POST", "/snapshot")
        return "snapshot on " + leader.node_id
    if kind == "kill_follower":
        n = rng.choice(followers)
        c.stop_node(n, graceful=False)
        c._spawn(n, join=True)
        c.wait_ready(n)
        return "kill+restart " + n.node_id
    if kind == "kill_leader":
        c.stop_node(leader, graceful=False)
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                if c.leader() is not leader:
                    break
            except RuntimeError:
                pass
            time.sleep(0.1)
        c._spawn(leader, join=True)
        c.wait_ready(leader)
        return "kill+restart leader " + leader.node_id
    n = rng.choice(followers)
    c.restart_node_fresh(n)
    return "rejoin fresh " + n.node_id


bad = 0
try:
    for it in range(ITER):
        L = Client(c.leader().url, timeout=15)
        reset_database(L)
        t = f"t{it}"
        L.execute([f"CREATE TABLE {t}(id INTEGER PRIMARY KEY, v INTEGER, w TEXT)",
                   f"CREATE INDEX {t}_v ON {t}(v)"])
        writes(t, rng.randint(5, 40))
        done = []
        # several faults in quick succession with DDL and writes in between,
        # as in the fuzzer episodes where the divergences were seen
        for k in range(rng.randint(2, 4)):
            done.append(fault(rng.choice(["kill_follower", "kill_leader", "kill_leader", "rejoin_fresh", "snapshot"])))
            L = Client(c.leader().url, timeout=15)
            L.execute([f"CREATE INDEX IF NOT EXISTS {t}_w{k} ON {t}(w DESC)"])
            writes(t, rng.randint(1, 30))
        c.wait_members(c.size, 20)
        diff = check_consistency(c)
        status = "OK" if not diff else "DIVERGED"
        print(f"[{it:3d}] {' / '.join(done)[:90]:90s} {status}", flush=True)
        if diff:
            bad += 1
            print("      converged:", diff["converged"], "digests:", diff["digests"])
            for tbl, per in list(diff["tables"].items())[:3]:
                print("      ", tbl, str(per)[:400])
finally:
    c.stop()
print(f"{bad}/{ITER} iterations diverged")

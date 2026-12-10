"""Smoke test of the harness + first probes of replica-divergence hypotheses."""
import sys, time, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rqfuzz.cluster import Cluster
from rqfuzz.client import Client
from rqfuzz.coverage import CoverageTracker

c = Cluster(Path("runs/smoke"), size=3, coverage=True)
t0 = time.time()
c.start()
print("cluster up in %.1fs, leader=%s" % (time.time() - t0, c.leader().node_id))
cov = CoverageTracker()
cov.ingest(c.snapshot_coverage()); print("coverage after boot: %.2f%% (%d/%d stmts)" % (cov.percent, cov.covered_statements, cov.total_statements))

L = Client(c.leader().url)

def node_rows(sql):
    c.wait_converged()
    out = {}
    for n in c.nodes:
        r = Client(n.url).query([sql], level="none")
        out[n.node_id] = r.results[0].get("values") if r.results else r.body
    return out

probes = {
  "default_random": ["CREATE TABLE p1(id INTEGER PRIMARY KEY, v DEFAULT (random()))",
                     "INSERT INTO p1(id) VALUES(1)"],
  "trigger_random": ["CREATE TABLE p2(id INTEGER PRIMARY KEY)", "CREATE TABLE p2log(v)",
                     "CREATE TRIGGER p2t AFTER INSERT ON p2 BEGIN INSERT INTO p2log VALUES(random()); END",
                     "INSERT INTO p2(id) VALUES(1)"],
  "orderby_random_delete": ["CREATE TABLE p3(id INTEGER PRIMARY KEY)",
                     "INSERT INTO p3 VALUES(1),(2),(3),(4),(5),(6),(7),(8),(9),(10)",
                     "DELETE FROM p3 WHERE id IN (SELECT id FROM p3 ORDER BY random() LIMIT 5)"],
  "randomblob_expr": ["CREATE TABLE p4(v)", "INSERT INTO p4 VALUES(randomblob(1+7))"],
  "random_plain": ["CREATE TABLE p5(v)", "INSERT INTO p5 VALUES(random())"],
}
checks = {"default_random": "SELECT * FROM p1", "trigger_random": "SELECT * FROM p2log",
          "orderby_random_delete": "SELECT * FROM p3 ORDER BY id",
          "randomblob_expr": "SELECT hex(v) FROM p4", "random_plain": "SELECT * FROM p5"}
for name, stmts in probes.items():
    r = L.execute(stmts)
    rows = node_rows(checks[name])
    same = len({json.dumps(v) for v in rows.values()}) == 1
    print(f"[{name}] errors={r.errors} consistent={same}")
    if not same:
        for k, v in rows.items(): print("    ", k, v)

cov.ingest(c.snapshot_coverage()); print("coverage now: %.2f%% (%d/%d stmts)" % (cov.percent, cov.covered_statements, cov.total_statements))
print("crashes:", c.check_crashes())
c.stop()

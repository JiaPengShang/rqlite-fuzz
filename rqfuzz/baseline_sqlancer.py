"""Baseline: the standard DBMS fuzzer SQLancer, driven against rqlite.

SQLancer has no rqlite backend, so it runs its SQLite3 generator (with TEMP
tables disabled, since rqlite only allows them inside one request) and logs
every statement it issues. An adapter then replays each generated database
against the rqlite cluster over the HTTP API:

    setup statements (DDL / DML / PRAGMA) -> /db/execute, one per request
    queries (SELECT)                      -> /db/query, level=weak

Explicit transaction control (BEGIN/COMMIT/...) is dropped because the rqlite
documentation declares it undefined. After each database the crash and
replica-consistency oracles run, and coverage is sampled periodically.

usage: python -m rqfuzz.baseline_sqlancer --minutes 20 --out runs/baseline-1 --seed 1
"""

from __future__ import annotations

import argparse
import os
import random
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .campaign import Campaign
from .client import Client
from .oracles import check_consistency, known_divergence_reasons, reset_database

ROOT = Path(__file__).resolve().parent.parent
SQLANCER_JAR = ROOT / "third_party/sqlancer/target/sqlancer-2.0.0.jar"
JAVA = os.environ.get("JAVA", "/Library/Java/JavaVirtualMachines/jdk-21.jdk/Contents/Home/bin/java")
ORACLES = ["NoREC", "WHERE", "AGGREGATE", "HAVING", "DISTINCT", "GROUP_BY", "FUZZER"]
TX = re.compile(r"^\s*(BEGIN|COMMIT|END|ROLLBACK|SAVEPOINT|RELEASE)\b", re.I)
SUFFIX = re.compile(r";?\s*-- \d+ms;\s*$")
# Statements that abort every node (bug B1). Once the crash has been recorded,
# later occurrences are skipped so the rest of the time budget is not spent
# restarting the cluster; the skips are counted.
KNOWN_CRASH = re.compile(r"PRAGMA\s+(\w+\.)?locking_mode\s*=", re.I)
SKIP_KNOWN = {"on": True, "armed": False}


def generate(seed: int, oracle: str, n_db: int, n_queries: int) -> list[list[str]]:
    """Run SQLancer once and return the statements of each generated database."""
    work = Path(tempfile.mkdtemp(prefix="sqlancer-"))
    try:
        subprocess.run([JAVA, "-jar", str(SQLANCER_JAR), "--num-threads", "1",
                        "--random-seed", str(seed), "--max-generated-databases", str(n_db),
                        "--num-queries", str(n_queries), "--log-each-select", "true",
                        "--timeout-seconds", "60", "--print-progress-information", "false",
                        "sqlite3", "--oracle", oracle, "--test-temp-tables", "false"],
                       cwd=work, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        dbs = []
        for log in sorted((work / "logs" / "sqlite3").glob("*-cur.log")):
            stmts = []
            for line in open(log, errors="replace"):
                if line.startswith("--") or not line.strip():
                    continue
                st = SUFFIX.sub("", line.rstrip("\n")).strip().rstrip(";")
                if st:
                    stmts.append(st)
            dbs.append(stmts)
        return dbs
    except subprocess.TimeoutExpired:
        return []
    finally:
        shutil.rmtree(work, ignore_errors=True)


def classify_error(msg: str) -> str:
    msg = re.sub(r"'[^']*'|\"[^\"]*\"|\d+", "_", msg)
    return msg[:80]


def trace(camp: Campaign, kind: str, payload, resp) -> None:
    """Append one request to the campaign trace (used to locate crash triggers)."""
    if not hasattr(camp, "_trace"):
        camp._trace = open(camp.out / "trace.log", "a")
    import json as _j
    import time as _t
    camp._trace.write(f"{_t.time():.3f}\t{kind}\t{resp.status}\t{resp.elapsed:.3f}\t"
                      f"{_j.dumps(payload)[:2000]}\t{_j.dumps(resp.errors)[:300]}\n")
    camp._trace.flush()


def replay(camp: Campaign, stmts: list[str], max_queries: int, rng: random.Random) -> None:
    cl = camp.cluster
    leader = Client(cl.leader().url)
    reset_database(leader)
    setup = [s for s in stmts if not s.upper().startswith("SELECT") and not TX.match(s)]
    queries = [s for s in stmts if s.upper().startswith("SELECT")][:max_queries]
    executed = []
    for st in setup:
        if SKIP_KNOWN["on"] and SKIP_KNOWN["armed"] and KNOWN_CRASH.search(st):
            camp.count("skipped_known_crash")
            continue
        r = leader.execute([st])
        trace(camp, "W", st, r)
        camp.count("stmts_write")
        if r.status < 0:
            camp.finding("timeout" if r.status == -1 else "conn_error", "write", {"stmt": st})
        if r.status >= 500:
            camp.finding("http5xx", classify_error(str(r.body)), {"stmt": st, "body": str(r.body)[:500]})
        for e in r.errors:
            camp.count("err:" + classify_error(e))
        executed.append(st)
        camp.snapshot()
    for i in range(0, len(queries), 20):
        batch = queries[i:i + 20]
        r = leader.query(batch, level="weak", db_timeout="5s")
        trace(camp, "R", batch, r)
        camp.count("stmts_read", len(batch))
        if r.status < 0:
            camp.finding("timeout" if r.status == -1 else "conn_error", "read", {"stmt": batch})
        if r.status >= 500:
            camp.finding("http5xx", classify_error(str(r.body)), {"stmt": batch, "body": str(r.body)[:500]})
        camp.snapshot()
    crashes = cl.check_crashes()
    if crashes:
        camp.finding("crash", crashes[0]["log_tail"][-200:], {"crashes": crashes, "stmts": executed[-20:]})
        if any(KNOWN_CRASH.search(x) for x in executed):
            SKIP_KNOWN["armed"] = True
        cl.stop()
        cl.start()
    diff = check_consistency(cl)
    if diff:
        reasons = known_divergence_reasons(executed)
        sig = ",".join(sorted(diff["tables"])) + "|" + ",".join(reasons or ["UNEXPLAINED"])
        camp.finding("divergence_known" if reasons else "divergence", sig,
                     {"diff": diff, "reasons": reasons, "stmts": executed[-50:]})
        cl.stop()
        cl.start()  # start again from a clean, consistent cluster


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--port", type=int, default=4101)
    ap.add_argument("--max-queries", type=int, default=200)
    ap.add_argument("--keep-known-crash", action="store_true",
                    help="do not skip locking_mode statements after the first crash")
    args = ap.parse_args()
    SKIP_KNOWN["on"] = not args.keep_known_crash
    rng = random.Random(args.seed)
    camp = Campaign("sqlancer-baseline", args.out, args.minutes, base_port=args.port)
    camp.start()
    seed = args.seed * 100000
    n_dbs = 0
    while camp.time_left():
        seed += 1
        for stmts in generate(seed, rng.choice(ORACLES), n_db=2, n_queries=args.max_queries):
            if not camp.time_left():
                break
            replay(camp, stmts, args.max_queries, rng)
            n_dbs += 1
    s = camp.finish({"databases": n_dbs})
    print(f"[baseline] dbs={n_dbs} coverage={s['coverage_pct']}% findings={s['unique_findings']}")


if __name__ == "__main__":
    main()

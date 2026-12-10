"""Replay the write statements of a baseline trace.log line range on a fresh
3-node cluster and report whether the replicas end up identical. With
--minimize, delta-debug the statement list down to a minimal diverging subset.

usage: python experiments/replay_trace.py runs/X/trace.log START END [--minimize]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from rqfuzz.client import Client  # noqa: E402
from rqfuzz.cluster import Cluster  # noqa: E402
from rqfuzz.oracles import check_consistency, reset_database  # noqa: E402


def load(trace: Path, start: int, end: int) -> list[str]:
    out = []
    for i, line in enumerate(open(trace), 1):
        if start <= i <= end:
            parts = line.rstrip("\n").split("\t")
            if parts[1] == "W":
                out.append(json.loads(parts[4]))
    return out


class Runner:
    def __init__(self, port: int):
        self.c = Cluster(ROOT / "runs" / "replay-trace-cluster" if not Path("/Volumes/rqram").is_dir()
                         else Path("/Volumes/rqram/replay-trace"), size=3, coverage=False, base_port=port,
                         extra_args=["-raft-snap", "128", "-raft-snap-int", "2s"])
        self.c.start()
        self.runs = 0

    def diverges(self, stmts: list[str], fresh: bool = True) -> dict | None:
        self.runs += 1
        if fresh:                       # connection state matters: restart from an empty cluster
            self.c.stop()
            for n in self.c.nodes:
                import shutil
                shutil.rmtree(n.data_dir, ignore_errors=True)
            self.c.start()
        else:
            reset_database(Client(self.c.leader().url))
        L = Client(self.c.leader().url)
        for s in stmts:
            L.execute([s])
        return check_consistency(self.c)


def ddmin(items: list[str], test) -> list[str]:
    n = 2
    while len(items) >= 2:
        chunk = max(1, len(items) // n)
        subsets = [items[i:i + chunk] for i in range(0, len(items), chunk)]
        reduced = False
        for i in range(len(subsets)):
            complement = [x for j, s in enumerate(subsets) if j != i for x in s]
            if complement and test(complement):
                items, n, reduced = complement, max(n - 1, 2), True
                print(f"  -> {len(items)} statements")
                break
        if not reduced:
            if n >= len(items):
                break
            n = min(len(items), n * 2)
    return items


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("trace", type=Path)
    ap.add_argument("start", type=int)
    ap.add_argument("end", type=int)
    ap.add_argument("--minimize", action="store_true")
    ap.add_argument("--port", type=int, default=4901)
    ap.add_argument("--tries", type=int, default=1, help="a subset diverges if any of N runs diverges")
    args = ap.parse_args()
    stmts = load(args.trace, args.start, args.end)
    print(f"{len(stmts)} write statements")
    r = Runner(args.port)
    d = r.diverges(stmts)
    print("full replay diverges:", bool(d), json.dumps(d)[:600] if d else "")
    if d and args.minimize:
        test = lambda xs: any(r.diverges(xs) for _ in range(args.tries))  # noqa: E731
        m = ddmin(stmts, test)
        print(f"\nminimal ({len(m)} statements, {r.runs} replays):")
        for s in m:
            print("  ", s)
    r.c.stop()


if __name__ == "__main__":
    main()

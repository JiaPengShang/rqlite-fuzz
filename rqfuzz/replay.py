"""Replay a recorded finding: regenerate its episode from the seeds and weights
stored in findings.jsonl, run it on a fresh cluster and print every request with
the rqlite and reference results side by side.

usage: python -m rqfuzz.replay runs/rqfuzz-1/findings.jsonl --match "divergence" [--nth 0]
       python -m rqfuzz.replay runs/rqfuzz-1/findings.jsonl --line 17
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

from .fuzzer import Fuzzer


def load_finding(path: Path, match: str | None, nth: int, line: int | None) -> dict:
    rows = [json.loads(x) for x in open(path)]
    if line is not None:
        return rows[line]
    hits = [r for r in rows if match is None or match in f"{r['oracle']}:{r['signature']}"]
    if not hits:
        raise SystemExit(f"no finding matches {match!r}")
    return hits[nth]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("findings", type=Path)
    ap.add_argument("--match")
    ap.add_argument("--nth", type=int, default=0)
    ap.add_argument("--line", type=int)
    ap.add_argument("--port", type=int, default=4701)
    ap.add_argument("--times", type=int, default=1, help="run the episode this many times")
    args = ap.parse_args()
    f = load_finding(args.findings, args.match, args.nth, args.line)
    ep_info = f["episode"]
    print(f"finding: {f['oracle']}  {f['signature']}")
    print(f"episode: schema_seed={ep_info['schema_seed']} body_seed={ep_info['body_seed']} "
          f"mode={ep_info['mode']} force_fault={ep_info.get('force_fault')}")
    fz = Fuzzer(Path("runs/replay"), 60, seed=0, port=args.port, coverage=False, verbose=True)
    fz.camp.cluster.start()
    fz.refresh_leader()
    fz.rng = random.Random(0)
    for i in range(args.times):
        fz.gen.w = dict(ep_info["weights"])
        ep = fz.gen.episode(ep_info["schema_seed"], ep_info["body_seed"], ep_info["mode"],
                            force_fault=ep_info.get("force_fault"))
        print(f"\n===== run {i + 1}: {len(ep.requests)} requests, tags={sorted(ep.tags)}")
        fz.run_episode(ep)
    print("\nfindings in replay:", [(k, v["count"]) for k, v in fz.camp.findings.items()])
    fz.camp.cluster.stop()


if __name__ == "__main__":
    main()

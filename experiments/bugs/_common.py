"""Shared helpers for the minimal bug reproductions (one 3-node cluster each)."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from rqfuzz.client import Client  # noqa: E402
from rqfuzz.cluster import Cluster  # noqa: E402


def cluster(name: str, port: int, size: int = 3) -> Cluster:
    base = Path(os.environ.get("RQFUZZ_DATA", "/Volumes/rqram"))
    if not base.is_dir():
        base = ROOT / "runs"
    c = Cluster(base / f"bug-{name}", size=size, coverage=False, base_port=port)
    c.start()
    return c


def per_node(c: Cluster, sql: str):
    c.wait_converged()
    return {n.node_id: Client(n.url).query([sql], level="none").results[0].get("values") for n in c.nodes}


def verdict(ok: bool, what: str) -> bool:
    print(("EXPECTED  " if ok else "BUG       ") + what)
    return ok

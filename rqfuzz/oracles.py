"""Test oracles shared by the baseline and by rqfuzz.

* crash oracle        - a node process died, or logged a Go panic
* consistency oracle  - after the cluster has converged, every replica must hold
                        exactly the same schema and rows (statement-based
                        replication must be deterministic)
* known divergences   - divergences which the rqlite documentation already
                        describes; these are filtered so that only new problems
                        are reported
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from .client import Client
from .cluster import Cluster

# Documented in https://rqlite.io/docs/api/non-deterministic/ - not bugs.
KNOWN_DIVERGENCE = [
    ("order_by_random", re.compile(r"order\s+by\b[^;]*\brandom(blob)?\s*\(", re.I | re.S)),
    ("schema_default_random", re.compile(r"\bdefault\b[^,;]*\brandom(blob)?\s*\(", re.I | re.S)),
    ("trigger_random", re.compile(r"create\s+(temp\w*\s+)?trigger\b.*\brandom(blob)?\s*\(", re.I | re.S)),
    ("randomblob_non_literal", re.compile(r"\brandomblob\s*\(\s*(?!\d+\s*\))", re.I)),
    ("localtime_modifier", re.compile(r"'(localtime|utc)'", re.I)),
]


def known_divergence_reasons(stmts: list[str], flags: dict | None = None) -> list[str]:
    reasons = []
    flags = flags or {}
    if "norwrandom" in flags or "noparse" in flags:
        reasons.append("flag_norwrandom_or_noparse")
    if "norwtime" in flags:
        reasons.append("flag_norwtime")
    text = "\n".join(stmts)
    for name, rx in KNOWN_DIVERGENCE:
        if rx.search(text):
            reasons.append(name)
    return reasons


def _norm(v: Any) -> Any:
    if isinstance(v, float):
        return round(v, 12)
    return v


def dump_state(client: Client) -> dict[str, list[str]]:
    """Schema plus every row of every table, read locally (level=none)."""
    out: dict[str, list[str]] = {}
    r = client.query(["SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"],
                     level="none")
    res = r.results[0] if r.results else {}
    if "error" in res:
        return {"__error__": [res["error"]]}
    master = res.get("values") or []
    out["__schema__"] = sorted(json.dumps(row) for row in master)
    tables = [row[1] for row in master if row[0] == "table"]
    if not tables:
        return out
    qs = [f'SELECT * FROM "{t.replace(chr(34), chr(34) * 2)}"' for t in tables]
    r = client.query(qs, level="none")
    for t, res in zip(tables, r.results):
        if "error" in res:
            out[t] = ["__error__ " + res["error"]]
        else:
            out[t] = sorted(json.dumps([_norm(v) for v in row]) for row in res.get("values") or [])
    return out


def state_digest(state: dict[str, list[str]]) -> str:
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()[:16]


def check_consistency(cluster: Cluster, timeout: float = 10) -> dict | None:
    """Return None if all live replicas agree, else a description of the difference."""
    converged = cluster.wait_converged(timeout)
    states = {n.node_id: dump_state(Client(n.url)) for n in cluster.nodes if n.alive()}
    digests = {k: state_digest(v) for k, v in states.items()}
    if len(set(digests.values())) <= 1:
        return None
    ref_id = cluster.leader().node_id
    ref = states[ref_id]
    diff = {}
    for nid, st in states.items():
        if nid == ref_id:
            continue
        for tbl in sorted(set(ref) | set(st)):
            if ref.get(tbl) != st.get(tbl):
                diff.setdefault(tbl, {})[nid] = {"leader": ref.get(tbl, [])[:5], "replica": st.get(tbl, [])[:5]}
    return {"converged": converged, "digests": digests, "leader": ref_id, "tables": diff}


def check_crash(cluster: Cluster) -> list[dict]:
    return cluster.check_crashes()


def reset_database(client: Client, max_passes: int = 6) -> bool:
    """Drop every user object so a new test database can start from scratch."""
    for _ in range(max_passes):
        r = client.query(["SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' "
                          "AND type IN ('trigger','view','table') ORDER BY type = 'table', name"],
                         level="strong")
        rows = (r.results[0].get("values") if r.results else None) or []
        if not rows:
            client.execute(["DELETE FROM sqlite_stat1"])  # may not exist; ignore errors
            return True
        stmts = [f'DROP {t.upper()} IF EXISTS "{n.replace(chr(34), chr(34) * 2)}"' for t, n in rows]
        client.execute(stmts)
    return False

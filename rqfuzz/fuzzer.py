"""rqfuzz: a coverage-guided, rqlite-aware fuzzer.

Each episode (see generator.py) runs against a 3-node rqlite cluster built with
Go coverage instrumentation, and in parallel against an in-memory reference
SQLite (Python's sqlite3). Oracles:

  O1 crash     a node exits, panics or aborts; HTTP 5xx; request time-outs
  O2 replicas  after the cluster converges every replica holds the same data
  O3 reference per-statement status, rows, rows_affected, last_insert_id and
               RETURNING rows must match the reference SQLite, and so must the
               final database (only for episodes whose nondeterminism is masked)
  O4 parser    statements SQLite accepts but rqlite's parser rejects are
               recorded, and a write is replayed with unmasked RANDOM() to see
               whether the parse gap lets replicas diverge
  O5 backup    a backup (SQL text or SQLite file) loaded back through
               /db/load must reproduce exactly the same database

Coverage feedback: coverage is sampled every few seconds; the new statements
are credited to the features (tags) used by the episodes of that window. Feature
probabilities move towards features that recently found new code, and episodes
from productive windows enter a corpus from which new episodes are derived
(same schema / new body, flipped mode, added fault).

usage: python -m rqfuzz.fuzzer --minutes 20 --out runs/rqfuzz-1 --seed 1
       [--no-guidance] [--plain]  (ablations)
"""

from __future__ import annotations

import argparse
import base64
import collections
import faulthandler
import math
import random
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from .campaign import Campaign
from .client import Client
from .generator import (DEFAULT_WEIGHTS, FAULTS, PRAGMA_DEFAULTS, RQLITE_AWARE, Episode, Gen,
                        Request, Stmt)
from .oracles import check_consistency


# ---------------------------------------------------------------- values
def norm_value(v):
    """Make rqlite (JSON) values and Python sqlite3 values comparable."""
    if isinstance(v, (bytes, bytearray)):
        return base64.b64encode(bytes(v)).decode()
    if isinstance(v, list):                      # ?blob_array
        try:
            return base64.b64encode(bytes(v)).decode()
        except (TypeError, ValueError):
            return str(v)
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, float):
        if math.isfinite(v) and v == int(v) and abs(v) < 2 ** 63:
            return int(v)
        return float(f"{v:.12g}")
    return v


def rows_counter(rows) -> collections.Counter:
    return collections.Counter(tuple(norm_value(x) for x in row) for row in rows)


RFC3339 = re.compile(r"^-?\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)$")
CONVERSIONS: collections.Counter = collections.Counter()
GO_INVALID = re.compile("[\udc80-\udcff]")
MAXINT = re.compile(r"9223372036854775807|0x7fffffffffffffff|\d[eE]\+?(19|[2-9]\d|\d{3,})\b", re.I)


def val_eq(a, r) -> bool:
    """Is rqlite's JSON value `a` an acceptable rendering of SQLite's value `r`?

    Besides exact equality this accepts three value conversions that rqlite's
    SQLite driver applies (they are counted, and reported once, separately):
    BLOBs in columns without a BLOB type come back as text; values in BOOLEAN
    columns come back as true/false; values in DATE/DATETIME/TIMESTAMP columns
    come back as RFC 3339 strings."""
    if isinstance(r, (bytes, bytearray)):
        if isinstance(a, list):
            return bytes(a) == r
        if a == base64.b64encode(r).decode():
            return True
        # Go replaces every invalid byte with U+FFFD; Python's "replace" may
        # replace a whole invalid sequence with a single U+FFFD.
        if a in (r.decode("utf-8", "replace"), GO_INVALID.sub("\ufffd", r.decode("utf-8", "surrogateescape"))):
            CONVERSIONS["blob_as_text"] += 1
            return True
        return False
    if isinstance(a, bool) and not isinstance(r, bool):
        CONVERSIONS["boolean"] += 1
        return True
    if isinstance(a, str) and RFC3339.match(a) and a != r:
        CONVERSIONS["datetime"] += 1
        return True
    if isinstance(a, (int, float)) and isinstance(r, (int, float)) and not isinstance(r, bool):
        return a == r or math.isclose(float(a), float(r), rel_tol=1e-12)
    return a == r


def rows_match(a_rows, r_rows) -> bool:
    if len(a_rows) != len(r_rows):
        return False
    left = list(a_rows)
    for rr in r_rows:
        for i, ar in enumerate(left):
            if len(ar) == len(rr) and all(val_eq(x, y) for x, y in zip(ar, rr)):
                del left[i]
                break
        else:
            return False
    return True


ERR_NORM = re.compile(r"'[^']*'|\"[^\"]*\"|\b\d+\b|\d+:\d+:|\b_\w*")


def norm_err(msg: str) -> str:
    return ERR_NORM.sub("_", msg or "")[:90]


# Constructs that make rqlite's rewriter corrupt a statement (B2, B3, B7). A
# write that contains one of them taints the rest of the episode, so later
# mismatches are attributed to it instead of being reported as new problems.
TAINTING = {"digit_sep", "hex_sep", "agg_orderby", "temp_qual", "limit_comma"}

ROOT_CONSTRUCTS = {"digit_sep", "hex_sep", "agg_orderby", "temp_qual", "limit_comma", "returning",
                   "flag:noparse", "multi", "pragma"}


def key(sql: str, stmt: Stmt | None = None, req: Request | None = None) -> str:
    """The constructs that past bugs depended on; used in finding signatures."""
    return ",".join(c for c in constructs(sql, stmt, req) if c in ROOT_CONSTRUCTS) or "-"


def constructs(sql: str, stmt: Stmt | None = None, req: Request | None = None) -> list[str]:
    """Coarse fingerprint used to de-duplicate findings."""
    out = []
    checks = [("digit_sep", r"\d_\d"), ("hex_sep", r"0x[0-9a-fA-F]*_"),
              ("agg_orderby", r"\b(group_concat|string_agg|json_group_array)\s*\((?:[^()]|\([^()]*\))*\bORDER\s+BY"),
              ("temp_qual", r"\btemp\s*\."), ("returning", r"\bRETURNING\b"), ("upsert", r"\bON CONFLICT\b"),
              ("window", r"\bOVER\b"), ("filter", r"\bFILTER\s*\("), ("cte", r"^\s*WITH\b"),
              ("json_op", r"->"), ("distinct_from", r"DISTINCT FROM"), ("random", r"random"),
              ("limit_comma", r"\bLIMIT\s+[^;]*?,"), ("pragma", r"^\s*PRAGMA|pragma_"),
              ("time", r"'now'|CURRENT_|unixepoch\(\)|time\(\)")]
    for name, rx in checks:
        if re.search(rx, sql, re.I):
            out.append(name)
    if stmt is not None and stmt.params is not None:
        out.append("params")
    if req is not None:
        out += [f"flag:{k}" for k in sorted(req.flags) if k in ("noparse", "transaction", "queue", "associative")]
        if req.multi:
            out.append("multi")
        out.append("ep:" + req.endpoint)
    return out


# ---------------------------------------------------------------- reference
REF_LIMIT_S = 10.0       # a reference statement taking longer than this is interrupted
EPISODE_WATCHDOG_S = 180  # dump all Python stacks if one episode runs longer than this


class RefDB:
    def __init__(self):
        self.db = None
        self.reset()

    def reset(self):
        if self.db is not None:
            self.db.close()
        self.db = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
        self.db.text_factory = lambda b: b.decode("utf-8", "replace")

    def _limit(self) -> None:
        deadline = time.monotonic() + REF_LIMIT_S
        self.db.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 20000)

    def run(self, sql: str, params) -> dict:
        self._limit()
        try:
            before = self.db.execute("SELECT last_insert_rowid()").fetchone()[0]
            cur = self.db.execute(sql, params if params is not None else ())
            rows = cur.fetchall()
            desc = cur.description
            ch, lid = self.db.execute("SELECT changes(), last_insert_rowid()").fetchone()
            return {"ok": True, "rows": rows if desc is not None else None, "changes": ch, "lastid": lid,
                    "lastid_changed": lid != before}
        except Exception as e:  # sqlite3.Error, OverflowError, ProgrammingError ...
            out = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            if isinstance(e, sqlite3.OperationalError) and str(e) == "interrupted":
                out["ref_timeout"] = True
            return out
        finally:
            self.db.set_progress_handler(None, 0)

    def execute_request(self, req: Request) -> list[dict]:
        out = []
        tx = bool(req.flags.get("transaction"))
        if tx:
            self.run("BEGIN", None)
        for s in req.stmts:
            res = self.run(s.render(), s.params)
            out.append(res)
            if not res["ok"] and (tx or req.multi):
                break
        if tx:
            if out and not out[-1]["ok"]:
                self.run("ROLLBACK", None)
            else:
                self.run("COMMIT", None)
        return out

    def dump(self) -> dict:
        self._limit()
        try:
            return self._dump()
        finally:
            self.db.set_progress_handler(None, 0)

    def _dump(self) -> dict:
        master = self.db.execute("SELECT type, name, tbl_name FROM sqlite_master").fetchall()
        st = {"__schema__": [list(r) for r in master if not r[1].startswith(SKIP_SCHEMA)]}
        for typ, name, _ in master:
            if typ == "table" and not name.startswith("sqlite_stat"):
                try:
                    st[name] = [list(x) for x in self.db.execute(f'SELECT * FROM "{name.replace(chr(34), chr(34) * 2)}"')]
                except sqlite3.Error as e:
                    st[name] = [["__error__", str(e)]]
        return st


def dump_rqlite(client: Client) -> dict:
    r = client.query(["SELECT type, name, tbl_name FROM sqlite_master"], level="none")
    master = (r.results[0].get("values") if r.results else None) or []
    st = {"__schema__": [list(x) for x in master if not x[1].startswith(SKIP_SCHEMA)]}
    tables = [x[1] for x in master if x[0] == "table" and not x[1].startswith("sqlite_stat")]
    if tables:
        r = client.query([f'SELECT * FROM "{t.replace(chr(34), chr(34) * 2)}"' for t in tables], level="none")
        for t, res in zip(tables, r.results):
            if "error" in res:
                st[t] = [["__error__", res["error"]]]
            else:
                st[t] = res.get("values") or []
    return st


SKIP_SCHEMA = ("sqlite_stat", "sqlite_autoindex", "sqlite_sequence")


def diff_dumps(a: dict, b: dict) -> dict:
    """Tables whose contents differ (a: rqlite, b: reference or another rqlite dump)."""
    out = {}
    for k in sorted(set(a) | set(b)):
        ra, rb = a.get(k, []), b.get(k, [])
        if not rows_match(ra, rb) and not rows_match(rb, ra):
            ca, cb = rows_counter(ra), rows_counter(rb)
            out[k] = {"only_first": [list(x) for x in (ca - cb)][:5], "only_second": [list(x) for x in (cb - ca)][:5]}
    return out


@dataclass
class Seed:
    schema_seed: int
    body_seed: int
    mode: str
    energy: float


# ---------------------------------------------------------------- fuzzer
class Fuzzer:
    def __init__(self, out: Path, minutes: float, seed: int, port: int = 4101,
                 guidance: bool = True, plain: bool = False, cov_interval: float = 3.0,
                 coverage: bool = True, verbose: bool = False):
        self.verbose = verbose
        self.rng = random.Random(seed)
        self.seed = seed
        self.guidance = guidance
        self.plain = plain
        self.camp = Campaign("rqfuzz" + ("-plain" if plain else "") + ("" if guidance else "-noguide"),
                             out, minutes, base_port=port, cov_interval=cov_interval, coverage=coverage)
        self.base_w = dict(DEFAULT_WEIGHTS)
        if plain:
            for f in RQLITE_AWARE:
                self.base_w[f] = 0.0
        self.weights = dict(self.base_w)
        self.gen = Gen(self.weights)
        self.ref = RefDB()
        self.corpus: list[Seed] = []
        self.window: list[set[str]] = []
        self.window_seeds: list[Seed] = []
        self.feat_stat = collections.defaultdict(lambda: [0.0, 0.0])   # tag -> [credit, uses]
        self.escalated: collections.Counter = collections.Counter()
        self.confirmed_gap_divergence: set[str] = set()
        self.leader_url = ""
        self.weight_history: list[dict] = []
        self.ep_reports: list[str] = []
        self.ep_taint: set[str] = set()

    # ------------------------------------------------------------ cluster helpers
    @property
    def cl(self):
        return self.camp.cluster

    def refresh_leader(self) -> None:
        for _ in range(100):
            try:
                self.leader_url = self.cl.leader().url
                return
            except RuntimeError:
                time.sleep(0.1)
        raise RuntimeError("cluster has no leader")

    def client(self, target: str = "leader") -> Client:
        if target == "follower":
            fol = [n for n in self.cl.nodes if n.alive() and n.url != self.leader_url]
            if fol:
                return Client(self.rng.choice(fol).url, timeout=15)
        return Client(self.leader_url, timeout=15)

    def restart_cluster(self, why: str) -> None:
        self.camp.count("cluster_restart")
        self.camp.count("cluster_restart:" + why)
        try:
            self.camp.snapshot(force=True)
        except Exception:
            pass
        self.cl.stop(graceful=False)
        self.cl.start()
        self.refresh_leader()

    def reset_db(self) -> None:
        c = self.client()
        c.execute([f"PRAGMA {k} = {v}" for k, v in PRAGMA_DEFAULTS.items()])
        for _ in range(6):
            r = c.query(["SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' "
                         "AND type IN ('trigger', 'view', 'table') ORDER BY type = 'table', name"], level="strong")
            rows = (r.results[0].get("values") if r.results else None) or []
            if not rows:
                break
            c.execute([f'DROP {t.upper()} IF EXISTS "{n.replace(chr(34), chr(34) * 2)}"' for t, n in rows])
        self.ref.reset()

    # ------------------------------------------------------------ faults
    def do_fault(self, kind: str) -> None:
        cl = self.cl
        self.camp.count("fault:" + kind)
        leader = cl.leader()
        followers = [n for n in cl.nodes if n.alive() and n is not leader]
        if kind != "snapshot":
            self.camp.snapshot(force=True)          # keep coverage of the node we stop
        if kind == "snapshot":
            Client(leader.url).raw("POST", "/snapshot")
        elif kind in ("restart_follower", "kill_follower") and followers:
            n = self.rng.choice(followers)
            cl.stop_node(n, graceful=(kind == "restart_follower"))
            cl._spawn(n, join=True)
            cl.wait_ready(n)
        elif kind == "kill_leader":
            cl.stop_node(leader, graceful=False)
            deadline = time.time() + 15
            while time.time() < deadline:
                try:
                    if cl.leader() is not leader:
                        break
                except RuntimeError:
                    pass
                time.sleep(0.1)
            cl._spawn(leader, join=True)
            cl.wait_ready(leader)
        elif kind == "rejoin_fresh" and followers:
            cl.restart_node_fresh(self.rng.choice(followers))
        cl.wait_members(cl.size, 20)
        self.refresh_leader()

    # ------------------------------------------------------------ sending
    def send(self, req: Request):
        c = self.client(req.target)
        flags = dict(req.flags)
        payload = req.payload()
        if req.endpoint == "execute":
            return c.execute(payload, **flags)
        level = flags.pop("level", "weak")
        if req.endpoint == "query":
            return c.query(payload, level=level, **flags)
        return c.request(payload, level=level, **flags)

    def analyze(self, sqls: list[str]) -> list[dict]:
        try:
            r = Client(self.leader_url).raw("POST", "/db/sql", json=sqls)
            return r.json().get("results", []) if r.status_code == 200 else []
        except Exception:
            return []

    def parse_sig(self, sql: str) -> str:
        res = self.analyze([sql])
        if res and res[0].get("error"):
            return "parse_err:" + norm_err(res[0]["error"])
        return "parse_ok"

    # ------------------------------------------------------------ oracles
    def report(self, ep: Episode, oracle: str, sig: str, **detail) -> None:
        self.ep_reports.append(oracle)
        detail["episode"] = {"schema_seed": ep.schema_seed, "body_seed": ep.body_seed, "mode": ep.mode,
                             "force_fault": ep.force_fault, "weights": ep.weights}
        if self.verbose:
            print(f"    !! {oracle}: {sig}")
        if self.camp.finding(oracle, sig, detail):
            print(f"[{self.camp.elapsed:7.1f}s] NEW {oracle}: {sig[:150]}", flush=True)

    def compare(self, ep: Episode, req: Request, a, rr: list[dict]) -> None:
        if a.status >= 500:
            self.report(ep, "http5xx", norm_err(str(a.body)), request=req.payload(), flags=req.flags,
                        body=str(a.body)[:500])
            return
        if a.status != 200:
            self.report(ep, "http4xx", f"{a.status}|{norm_err(str(a.body))}", request=req.payload(),
                        flags=req.flags, body=str(a.body)[:500], reference=[x.get("error") for x in rr])
            return
        if req.flags.get("queue"):
            return
        results = a.results if isinstance(a.body, dict) else []
        if req.multi:
            a_err = any("error" in x for x in results)
            r_err = any(not x["ok"] for x in rr)
            if a_err != r_err:
                self.report(ep, "status_mismatch", "multi|" + ",".join(constructs(req.payload()[0], None, req)),
                            request=req.payload(), rqlite=results, reference=rr)
            return
        masked = ep.mode == "masked"
        if not masked:
            return
        taint_before = set(self.ep_taint)
        for s in req.stmts:
            if s.kind == "write" and (s.slots or s.returning) and not req.flags.get("noparse"):
                self.ep_taint |= TAINTING & set(constructs(s.render()))
        after = ("|after:" + ",".join(sorted(taint_before))) if taint_before else ""
        for i, s in enumerate(req.stmts):
            if i >= len(results) or i >= len(rr):
                break
            ar, ro = results[i], rr[i]
            a_ok = "error" not in ar
            sql = s.render()
            self.camp.count("stmts_compared")
            if a_ok != ro["ok"]:
                sig = f"{s.kind}|a_ok={a_ok}|{self.parse_sig(sql)}|{key(sql, s, req)}"
                self.report(ep, "status_mismatch", sig, sql=sql, params=s.params, flags=req.flags,
                            rqlite=ar, reference=ro.get("error"), constructs=constructs(sql, s, req))
                continue
            if not a_ok or not masked or s.kind == "other":
                continue
            a_rows = ar.get("values")
            if a_rows is None and "rows" in ar:            # associative form
                a_rows = [list(x.values()) for x in ar["rows"]]
                assoc = True
            else:
                assoc = False
            if ro["rows"] is not None:
                if a_rows is None and "columns" not in ar:
                    if s.returning and req.flags.get("noparse"):
                        if ar.get("rows_affected", 0) != ro["changes"]:
                            self.report(ep, "wrong_rows_affected", "noparse_returning",
                                        sql=sql, params=s.params, rqlite=ar, expected_changes=ro["changes"])
                    elif s.returning:
                        self.report(ep, "returning_lost", self.parse_sig(sql) + "|" + key(sql, s, req),
                                    sql=sql, params=s.params, flags=req.flags, rqlite=ar,
                                    expected_rows=[list(x) for x in ro["rows"][:5]])
                    continue
                a_rows = a_rows or []
                if s.limited or s.order_sensitive or assoc:
                    same = len(a_rows) == len(ro["rows"])
                else:
                    same = rows_match(a_rows, ro["rows"])
                if not same:
                    rewritten = "rewritten" if (s.slots or s.returning) and (
                        req.endpoint != "query" or req.flags.get("level") == "strong") else "not_rewritten"
                    sig = f"rows|{s.kind}|{rewritten}|{self.parse_sig(sql)}|{key(sql, s, req)}{after}"
                    self.report(ep, "result_mismatch", sig, sql=sql, params=s.params, flags=req.flags,
                                rqlite=[list(x) for x in a_rows[:8]], reference=[list(x) for x in ro["rows"][:8]])
            elif s.dml:
                if ar.get("rows_affected", 0) != ro["changes"]:
                    self.report(ep, "wrong_rows_affected", f"{s.dml}|{self.parse_sig(sql)}|{key(sql, s, req)}", sql=sql, params=s.params, flags=req.flags,
                                rqlite=ar, expected_changes=ro["changes"])
                elif s.dml == "insert" and ro["lastid_changed"] and ar.get("last_insert_id", 0) != ro["lastid"]:
                    self.report(ep, "wrong_last_insert_id", f"{self.parse_sig(sql)}|{key(sql, s, req)}", sql=sql, params=s.params, flags=req.flags,
                                rqlite=ar, expected=ro["lastid"])

    def check_crash(self, ep: Episode) -> bool:
        crashes = self.cl.check_crashes()
        if not crashes:
            return False
        lines = []
        for c in crashes:
            hits = [l for l in c["log_tail"].splitlines() if "panic" in l or "fatal error" in l]
            lines.append(hits[-1] if hits else f"exit {c['exit_code']}")
        sig = norm_err(re.sub(r"^.*?\] \S+ \S+ ", "", lines[0]))
        last = [r.payload() for r in ep.requests[-3:]]
        self.report(ep, "crash", sig, crashes=[{k: v for k, v in c.items() if k != "log_tail"} for c in crashes],
                    log=lines, last_requests=last)
        self.restart_cluster("crash")
        return True

    def raw_writes(self, ep: Episode, with_flags: bool = False):
        out = [(s, r) for r in ep.requests for s in r.stmts if s.raw and s.slots and s.kind == "write"]
        return out if with_flags else [s for s, _ in out]

    def check_replicas(self, ep: Episode) -> None:
        diff = check_consistency(self.cl)
        if not diff:
            return
        self.camp.count("divergence")
        cause = []
        if any(r.flags.get("noparse") for _, r in self.raw_writes(ep, with_flags=True)):
            cause.append("known:noparse_disables_rewriting")
        for s in self.raw_writes(ep):
            p = self.parse_sig(s.render())
            if p != "parse_ok":
                cause.append("gap:" + p)
        # SQLite picks a random rowid once a table holds the largest one (B9)
        if any(MAXINT.search(s.render()) for r in ep.requests for s in r.stmts):
            cause.append("maxrowid")
        if not cause:
            raw_forms = sorted({sl.raw.split("(")[0] for s in self.raw_writes(ep) for sl in s.slots})
            faults = sorted(t for t in ep.tags if t.startswith("fault:"))
            cause = [f"{ep.mode}|" + ",".join(raw_forms) + "|" + ",".join(faults)]
        self.report(ep, "divergence", cause[0], diff=diff,
                    raw_statements=[s.render() for s in self.raw_writes(ep)][:10])
        self.repair()

    def repair(self) -> None:
        self.reset_db()
        if check_consistency(self.cl):
            self.restart_cluster("divergence")

    def escalate_gaps(self, ep: Episode, gaps: list[tuple[Stmt, str]]) -> None:
        """A write that rqlite cannot parse is not rewritten: replay it with raw
        RANDOM() and check whether the replicas diverge."""
        for s, sig in gaps:
            if s.kind != "write" or not s.slots or sig in self.confirmed_gap_divergence or self.escalated[sig] >= 3:
                continue
            self.escalated[sig] += 1
            self.camp.count("escalations")
            sql = s.render(raw=True)
            payload = [sql] if s.params is None else ([sql, s.params] if isinstance(s.params, dict) else [sql, *s.params])
            r = Client(self.leader_url).execute([payload])
            if r.status != 200 or any("error" in x for x in r.results):
                continue
            diff = check_consistency(self.cl)
            if diff:
                self.confirmed_gap_divergence.add(sig)
                self.report(ep, "divergence", "gap:" + sig, statement=sql, params=s.params, diff=diff,
                            via="parser-gap escalation")
                self.repair()
                return

    def check_parser(self, ep: Episode, executed: list[tuple[Stmt, dict]]) -> None:
        cand = [(s, s.render()) for s, ro in executed if ro.get("ok")]
        if not cand:
            return
        res = self.analyze([sql for _, sql in cand])
        gaps = []
        for (s, sql), r in zip(cand, res):
            if r.get("error"):
                sig = norm_err(r["error"])
                gaps.append((s, sig))
                self.camp.count("parser_gaps")
                self.report(ep, "parser_gap", sig, sql=sql)
        if gaps:
            self.escalate_gaps(ep, gaps)

    def backup_roundtrip(self, ep: Episode) -> None:
        c = Client(self.leader_url, timeout=30)
        self.cl.wait_converged()
        before = dump_rqlite(c)
        fmt = self.rng.choice(["sql", "binary"])
        self.camp.count("backup:" + fmt)
        b = c.raw("GET", "/db/backup" + ("?fmt=sql" if fmt == "sql" else ""))
        if b.status_code != 200:
            self.report(ep, "backup", f"{fmt}|backup_status_{b.status_code}", body=b.text[:300])
            return
        self.reset_db()
        ctype = "text/plain" if fmt == "sql" else "application/octet-stream"
        lr = c.raw("POST", "/db/load", data=b.content, headers={"Content-Type": ctype})
        body = lr.text[:500]
        if lr.status_code != 200 or '"error"' in body:
            self.report(ep, "backup", f"{fmt}|load_failed|{norm_err(body)}", body=body,
                        dump=b.text[:3000] if fmt == "sql" else None)
            return
        self.cl.wait_converged()
        after = dump_rqlite(c)
        d = diff_dumps(before, after)
        if d:
            kinds = sorted({("schema" if k == "__schema__" else "rows") for k in d})
            self.report(ep, "backup", f"{fmt}|mismatch|{','.join(kinds)}", diff=d,
                        dump=b.text[:3000] if fmt == "sql" else None)
        diff = check_consistency(self.cl)
        if diff:
            self.report(ep, "divergence", f"after_load_{fmt}", diff=diff)
            self.repair()

    # ------------------------------------------------------------ episode
    def run_episode(self, ep: Episode) -> None:
        self.camp.count("episodes")
        self.camp.count("episodes:" + ep.mode)
        self.reset_db()
        self.ep_reports: list[str] = []
        self.ep_taint: set[str] = set()
        faulthandler.dump_traceback_later(EPISODE_WATCHDOG_S, exit=False)
        try:
            self._run_episode(ep)
        finally:
            faulthandler.cancel_dump_traceback_later()

    def _run_episode(self, ep: Episode) -> None:
        executed: list[tuple[Stmt, dict]] = []
        ref_valid = True
        for req in ep.requests:
            if req.fault_before:
                try:
                    self.do_fault(req.fault_before)
                except Exception as e:
                    self.report(ep, "fault_failed", f"{req.fault_before}|{norm_err(str(e))}", error=str(e))
                    if not self.check_crash(ep):
                        self.restart_cluster("fault_failed")
                    return
            a = self.send(req)
            self.camp.count("requests")
            self.camp.count("statements", len(req.stmts))
            if a.status < 0:
                if self.check_crash(ep):
                    return
                self.report(ep, "timeout" if a.status == -1 else "conn_error",
                            ",".join(constructs(" ".join(map(str, req.payload())), None, req)),
                            request=req.payload(), flags=req.flags)
                self.restart_cluster("timeout")
                return
            rr = self.ref.execute_request(req)
            if any(r.get("ref_timeout") for r in rr):
                # the reference could not finish in time: its state is no longer comparable
                self.camp.count("ref_timeout")
                ref_valid = False
            if self.verbose:
                print(f"--> {req.endpoint} target={req.target} flags={req.flags} multi={req.multi}"
                      + (f" fault_before={req.fault_before}" if req.fault_before else ""))
                for i, s in enumerate(req.stmts):
                    print(f"    [{i}] {s.render()}" + (f"   params={s.params}" if s.params is not None else ""))
                print(f"    rqlite   : {a.status} {str(a.body)[:600]}")
                print(f"    reference: {str(rr)[:600]}")
            if ref_valid:
                self.compare(ep, req, a, rr)
            executed += list(zip(req.stmts, rr))
        if self.check_crash(ep):
            return
        self.check_replicas(ep)
        if ep.mode == "masked":
            d = diff_dumps(dump_rqlite(Client(self.leader_url)), self.ref.dump()) if ref_valid else {}
            earlier = {"result_mismatch", "status_mismatch", "wrong_rows_affected", "returning_lost", "http5xx"}
            if d and earlier & set(self.ep_reports):
                self.camp.count("state_mismatch_after_stmt_mismatch")
            elif d:
                faults = sorted(t for t in ep.tags if t.startswith("fault:"))
                after = ("|after:" + ",".join(sorted(self.ep_taint))) if self.ep_taint else ""
                self.report(ep, "state_mismatch", ",".join(sorted(k if k == "__schema__" else "rows" for k in d))
                            + "|" + ",".join(faults) + after, diff=d)
            if not self.plain:
                self.check_parser(ep, executed)
        if ep.backup_check:
            self.backup_roundtrip(ep)

    # ------------------------------------------------------------ guidance
    def next_episode(self) -> Episode:
        self.gen.w = self.weights
        if self.guidance and self.corpus and self.rng.random() < 0.35:
            total = sum(s.energy for s in self.corpus)
            x = self.rng.random() * total
            for seed in self.corpus:
                x -= seed.energy
                if x <= 0:
                    break
            seed.energy *= 0.8
            op = self.rng.choice(["body", "body", "body", "mode", "mode", "fault"])
            if op == "body":
                ep = self.gen.episode(seed.schema_seed, self.rng.getrandbits(48), seed.mode)
            elif op == "mode":
                ep = self.gen.episode(seed.schema_seed, seed.body_seed, "raw" if seed.mode == "masked" else "masked")
            else:
                ep = self.gen.episode(seed.schema_seed, seed.body_seed, seed.mode,
                                      force_fault=self.rng.choice(FAULTS) if not self.plain else None)
            ep.tags.add("mut:" + op)
            self.camp.count("mutated_episodes")
        else:
            ep = self.gen.episode(self.rng.getrandbits(48), self.rng.getrandbits(48))
        return ep

    def learn(self, new_blocks: int) -> None:
        if not self.window:
            return
        # Credit is time-weighted: a feature's score is the number of newly
        # covered blocks per second spent in episodes that used it, so costly
        # features (e.g. fault injection) must earn their time.
        total_t = sum(d for _, d in self.window) or 1e-9
        per_s = new_blocks / total_t
        for st in self.feat_stat.values():          # forget slowly
            st[0] *= 0.97
            st[1] *= 0.97
        for tags, dur in self.window:
            for t in tags:
                self.feat_stat[t][0] += per_s * dur
                self.feat_stat[t][1] += dur
        if new_blocks > 0:
            for s in self.window_seeds:
                s.energy = max(new_blocks / len(self.window), 0.5)
                self.corpus.append(s)
            self.corpus.sort(key=lambda s: -s.energy)
            del self.corpus[300:]
        if self.guidance:
            scores = {f: (self.feat_stat[f][0] + 1) / (self.feat_stat[f][1] + 10)
                      for f in self.base_w if self.base_w[f] > 0}
            mean = sum(scores.values()) / max(len(scores), 1)
            for f, sc in scores.items():
                factor = min(max(sc / mean, 0.5), 2.0)
                self.weights[f] = min(self.base_w[f] * factor, 0.95)
        self.window, self.window_seeds = [], []

    # ------------------------------------------------------------ main
    def run(self) -> dict:
        self.camp.start()
        self.refresh_leader()
        last_print = 0.0
        while self.camp.time_left():
            ep = self.next_episode()
            t_ep = time.time()
            try:
                self.run_episode(ep)
            except Exception as e:                  # harness problem: record and recover
                self.camp.count("harness_error")
                self.report(ep, "harness_error", f"{type(e).__name__}|{norm_err(str(e))}", error=repr(e)[:500])
                try:
                    self.restart_cluster("harness_error")
                except Exception:
                    time.sleep(2)
                    self.restart_cluster("harness_error")
            self.window.append((ep.tags, time.time() - t_ep))
            self.window_seeds.append(Seed(ep.schema_seed, ep.body_seed, ep.mode, 1.0))
            new = self.camp.snapshot()
            if new is not None:
                self.learn(new)
            if time.time() - last_print > 30:
                last_print = time.time()
                c = self.camp.counters
                print(f"[{self.camp.elapsed:7.1f}s] episodes={c.get('episodes', 0)} stmts={c.get('statements', 0)} "
                      f"cov={self.camp.cov.percent:.2f}% findings={len(self.camp.findings)} corpus={len(self.corpus)}",
                      flush=True)
                self.weight_history.append({"t": round(self.camp.elapsed, 1),
                                            **{k: round(v, 3) for k, v in self.weights.items()}})
        for k, v in CONVERSIONS.items():
            self.camp.counters["conversion:" + k] = v
        for k, v in CONVERSIONS.items():
            self.camp.counters["conversion:" + k] = v
        top = sorted(((v[0] / max(v[1], 1e-9), k) for k, v in self.feat_stat.items() if v[1] >= 3), reverse=True)
        return self.camp.finish({"seed": self.seed, "guidance": self.guidance, "plain": self.plain,
                                 "final_weights": self.weights, "weight_history": self.weight_history,
                                 "feature_yield": [(k, round(v, 3)) for v, k in top[:40]],
                                 "corpus_size": len(self.corpus)})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--port", type=int, default=4101)
    ap.add_argument("--no-guidance", action="store_true")
    ap.add_argument("--plain", action="store_true", help="disable rqlite-aware features (ablation)")
    args = ap.parse_args()
    f = Fuzzer(args.out, args.minutes, args.seed, args.port, guidance=not args.no_guidance, plain=args.plain)
    s = f.run()
    print(f"[rqfuzz] episodes={s['counters'].get('episodes')} coverage={s['coverage_pct']}% "
          f"findings={s['unique_findings']}")
    for x in s["findings"]:
        print(f"  {x['oracle']:20s} x{x['count']:<4d} {x['signature'][:120]}")


if __name__ == "__main__":
    main()

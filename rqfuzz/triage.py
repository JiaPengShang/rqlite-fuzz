"""Map raw findings (findings.jsonl of rqfuzz or the SQLancer baseline) to the
root-cause bugs confirmed by the minimal reproductions in experiments/bugs/.

Each rule was written after a finding had been replayed and minimised, so a
finding that matches no rule is "unclassified" and has to be looked at by hand.

usage: python -m rqfuzz.triage runs/X [runs/Y ...]      # table per run
       python -m rqfuzz.triage --json runs/X ...         # machine-readable
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

BUGS = {
    "B1": "PRAGMA locking_mode=EXCLUSIVE aborts every node",
    "B2": "digit separators (1_000) are mis-tokenised; rewritten SQL stores/returns wrong values",
    "B3": "statements rqlite cannot parse are replicated without rewriting RANDOM(): replicas diverge",
    "B4": "RETURNING rows silently dropped when rqlite cannot parse the statement",
    "B5": "with ?noparse, RETURNING statements report the previous statement's rows_affected",
    "B6": "an infinite REAL in a result turns the whole response into HTTP 500 (write still committed)",
    "B7": "LIMIT <offset>, <count> is re-printed as LIMIT <offset> OFFSET <count>",
    "B8": "SQL backup of a database with an FTS5 table cannot be loaded",
    "B9": "after the largest rowid is used, SQLite picks random rowids: replicas diverge",
    "B10": "RANDOM() in GROUP BY is rewritten to a literal; SQLite folds `literal IS NOT NULL` to 1 = group by column 1",
    "B11": "a DATETIME value with year > 9999 makes every read of that column fail (Time.MarshalText)",
    "S1": "(SQLite behaviour) schema PRAGMAs on a stale read connection return no rows",
}
KNOWN = "known"          # documented limitation or documented value conversion
PARSER = "parser_gap"    # SQLite accepts, rqlite's parser rejects (input to B3/B4)
SYMPTOM = "symptom"      # node unreachable; the cause is recorded as a crash finding
NOISE = "noise"          # oracle-side representation difference (invalid UTF-8 replacement)
ENV = "env"              # test environment ran out of space (the shared RAM disk filled up)

RANDOM_ROWID_MIN = 2 ** 53  # rowids this large only appear here when SQLite picks them at random
INF = re.compile(r"-?Infinity")


def _diffs(f: dict) -> list[dict]:
    d = f.get("diff")
    return [v for v in d.values() if isinstance(v, dict)] if isinstance(d, dict) else []


def _collapse_fffd(v):
    if isinstance(v, str):
        return re.sub("\ufffd+", "\ufffd", v)
    if isinstance(v, list):
        return [_collapse_fffd(x) for x in v]
    return v


def _only_utf8_replacement(f: dict) -> bool:
    ds = _diffs(f)
    if not ds or "\ufffd" not in json.dumps(ds, ensure_ascii=False):
        return False
    return all(sorted(map(json.dumps, _collapse_fffd(d.get("only_first", []))))
               == sorted(map(json.dumps, _collapse_fffd(d.get("only_second", [])))) for d in ds)


def _rows_equal_modulo_fffd(f: dict) -> bool:
    a, r = f.get("rqlite"), f.get("reference")
    if not isinstance(a, list) or not isinstance(r, list) or "\ufffd" not in json.dumps([a, r], ensure_ascii=False):
        return False
    return json.dumps(_collapse_fffd(a)) == json.dumps(_collapse_fffd(r))


def _sql_text(f: dict) -> str:
    return json.dumps([f.get("sql"), f.get("request")], ensure_ascii=False)


GROUPBY_RANDOM = re.compile(r"GROUP\s+BY[^;]*?\brandom(blob)?\s*\(", re.I)


def _empty_read_with_inf(f: dict) -> bool:
    # the state dump reads every table in one request: one ±Inf value makes the
    # whole request fail with HTTP 500 (B6), so all tables look empty on rqlite
    ds = _diffs(f)
    return bool(ds) and all(not d.get("only_first") for d in ds) and bool(INF.search(json.dumps(ds)))


def classify(f: dict) -> str:
    o, sig = f["oracle"], f.get("signature", "")
    text = json.dumps(f, default=str)
    if o == "parser_gap":
        return PARSER
    if o in ("crash", "http5xx", "status_mismatch") and re.search(r"disk is full|no space left on device", text, re.I):
        return ENV
    if o in ("crash",) and re.search(r"locking_mode|database is locked", text, re.I):
        return "B1"
    if o in ("timeout", "conn_error") and re.search(r"locking_mode", text, re.I):
        return "B1"
    if o == "http5xx" and re.search(r"Inf|MarshalJSON", text):
        return "B6"
    if o in ("timeout", "conn_error", "fault_failed") or (o == "http5xx" and "leader not found" in sig):
        return SYMPTOM
    if o == "wrong_rows_affected" and sig.startswith("noparse_returning"):
        return "B5"
    if o == "returning_lost":
        return "B4"
    if o == "backup" and re.search(r"_(config|data|idx|docsize|content) already exists|already exists", text):
        return "B8"
    if o in ("divergence", "divergence_known"):
        if sig.startswith("known:") or o == "divergence_known":
            return KNOWN
        if sig.startswith("gap:"):
            return "B3"
        if sig.startswith("maxrowid") or ("UNEXPLAINED" in sig and re.search(r"9223372036854775807|0x7fffffffffffffff|\d[eE]\+?(19|[2-9]\d|\d{3,})\b", text, re.I)):
            return "B9"
    if re.search(r"year outside of range", text):
        return "B11"
    if (o in ("status_mismatch", "result_mismatch", "wrong_rows_affected") and "not_rewritten" not in sig
            and GROUPBY_RANDOM.search(_sql_text(f))):
        return "B10"
    if o == "result_mismatch" and _rows_equal_modulo_fffd(f):
        return NOISE
    if o == "wrong_last_insert_id":
        got = (f.get("rqlite") or {}).get("last_insert_id")
        exp = f.get("expected")
        if isinstance(got, int) and isinstance(exp, int) and got != exp and min(got, exp) > RANDOM_ROWID_MIN:
            return "B9"
    if o == "state_mismatch":
        if _only_utf8_replacement(f):
            return NOISE
        if _empty_read_with_inf(f):
            return "B6"
    if o in ("result_mismatch", "state_mismatch", "status_mismatch", "wrong_rows_affected",
             "wrong_last_insert_id", "divergence"):
        main, _, after = sig.partition("|after:")
        if "pragma" in main.split("|")[-1].split(","):
            return "S1"
        for src in (main, after):
            parts = set(re.split(r"[|,]", src))
            if parts & {"digit_sep", "hex_sep"}:
                return "B2"
            if "limit_comma" in parts:
                return "B7"
            if parts & {"agg_orderby", "temp_qual"}:
                return "B3"
    return "unclassified"


CASCADE_WINDOW_S = 120


def _episode_key(f: dict):
    e = f.get("episode") or {}
    return (e.get("schema_seed"), e.get("body_seed"), e.get("mode"), e.get("force_fault"))


def classify_run(findings: list[dict]) -> list[str]:
    """classify() plus attribution inside one episode: an unclassified finding that
    follows a finding of a known bug in the same episode (same seeds, within
    CASCADE_WINDOW_S) is a downstream effect of that bug, labelled cascade:<bug>.
    Cascades are not counted as discoveries of the bug."""
    labels = [classify(f) for f in findings]
    last: dict = {}
    for i in sorted(range(len(findings)), key=lambda k: findings[k]["t"]):
        f, k = findings[i], _episode_key(findings[i])
        if k[0] is None:
            continue
        if labels[i] in BUGS:
            last[k] = (labels[i], f["t"])
        elif labels[i] == "unclassified" and k in last and f["t"] - last[k][1] <= CASCADE_WINDOW_S:
            labels[i] = "cascade:" + last[k][0]
    return labels


def load(run: Path) -> list[dict]:
    p = run / "findings.jsonl"
    return [json.loads(x) for x in open(p)] if p.exists() else []


def triage(run: Path) -> dict:
    out: dict[str, dict] = {}
    fs = load(run)
    for f, b in zip(fs, classify_run(fs)):
        e = out.setdefault(b, {"first_t": f["t"], "records": 0, "signatures": set()})
        e["first_t"] = min(e["first_t"], f["t"])
        e["records"] += 1
        e["signatures"].add(f"{f['oracle']}:{f.get('signature', '')}")
    summ = {}
    sp = run / "summary.json"
    if sp.exists():
        s = json.loads(sp.read_text())
        summ = {"coverage_pct": s.get("coverage_pct"), "elapsed_s": s.get("elapsed_s")}
    return {"run": str(run), **summ,
            "bugs": {k: {"first_t": v["first_t"], "records": v["records"], "signatures": len(v["signatures"])}
                     for k, v in sorted(out.items())},
            "unclassified": sorted(out.get("unclassified", {}).get("signatures", []))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+", type=Path)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    res = [triage(r) for r in args.runs]
    if args.json:
        print(json.dumps(res, indent=1))
        return
    for r in res:
        print(f"\n== {r['run']}  coverage={r.get('coverage_pct')}%  elapsed={r.get('elapsed_s')}s")
        for b, v in r["bugs"].items():
            print(f"  {b:13s} first at {v['first_t']:7.1f}s  records={v['records']:5d}  "
                  f"signatures={v['signatures']:3d}  {BUGS.get(b, '')[:70]}")
        for s in r["unclassified"][:15]:
            print("    ? " + s[:150])


if __name__ == "__main__":
    main()

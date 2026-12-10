"""Exploration: how often does rqlite's SQL parser reject, or its AST printer
change, statements which SQLite itself accepts?

Input: SQLancer statement logs. For every database log, the non-SELECT setup
statements are applied to an in-memory reference SQLite database. Then each
statement is (1) compiled by SQLite via EXPLAIN, (2) sent to rqlite's /db/sql
analyzer with ?norwrandom&norwtime so the "rewritten" text is a pure parse ->
print round trip, and (3) if both accept it, the original and the printed SQL
are executed against copies of the reference database and their results
compared.
"""
import json
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rqfuzz.cluster import http_session  # noqa: E402

RQ = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:4101"
LOGS = sys.argv[2:] or []
s = http_session()
TX = re.compile(r"^\s*(BEGIN|COMMIT|END|ROLLBACK|SAVEPOINT|RELEASE)\b", re.I)


def statements(path):
    for line in open(path, errors="replace"):
        if line.startswith("--") or not line.strip():
            continue
        line = re.sub(r"; -- \d+ms;\s*$", "", line.rstrip("\n"))
        yield line.rstrip().rstrip(";")


def analyze(batch):
    r = s.post(RQ + "/db/sql", params={"norwrandom": "", "norwtime": ""},
               data=json.dumps(batch), timeout=30)
    if r.status_code != 200:
        return [{"error": f"HTTP {r.status_code}: {r.text[:200]}", "http": r.status_code}] * len(batch)
    return r.json()["results"]


def run(conn, sql):
    try:
        cur = conn.execute(sql)
        rows = cur.fetchall()
        return ("ok", sorted(map(repr, rows)))
    except Exception as e:  # noqa: BLE001
        return ("err", type(e).__name__)


stats = Counter()
examples = {"parser_gap": [], "printer_diff": [], "http_error": []}
for log in LOGS:
    ref = sqlite3.connect(":memory:")
    setup, queries = [], []
    for st in statements(log):
        if TX.match(st):
            continue
        (queries if st.upper().startswith("SELECT") else setup).append(st)
    for st in setup:
        try:
            ref.execute(st)
        except Exception:  # noqa: BLE001
            pass
    ref.commit()
    uniq = list(dict.fromkeys(setup + queries[:3000]))
    accepted = []
    for st in uniq:
        try:
            ref.execute("EXPLAIN " + st).fetchall()
            accepted.append(st)
        except Exception:  # noqa: BLE001
            stats["sqlite_rejects"] += 1
    for i in range(0, len(accepted), 200):
        batch = accepted[i:i + 200]
        for st, res in zip(batch, analyze(batch)):
            stats["checked"] += 1
            if res.get("http"):
                stats["http_error"] += 1
                examples["http_error"].append((st, res["error"]))
                continue
            if res.get("error"):
                stats["parser_gap"] += 1
                examples["parser_gap"].append((st, res["error"]))
                continue
            printed = res.get("rewritten", "")
            if printed.strip() == st.strip():
                stats["identical_text"] += 1
                continue
            if not st.upper().startswith("SELECT"):
                stats["printed_dml_unchecked"] += 1
                continue
            a, b = run(ref, st), run(ref, printed)
            if a != b:
                stats["printer_diff"] += 1
                examples["printer_diff"].append((st, printed, a[0], b[0]))
            else:
                stats["printer_same_result"] += 1

print(json.dumps(stats, indent=1))
for k, v in examples.items():
    print(f"\n=== {k}: {len(v)} (showing 6)")
    for e in v[:6]:
        print("  ", json.dumps(e)[:600])
out = Path("runs/explore_sql_fidelity.json")
out.write_text(json.dumps({"stats": stats, "examples": examples}, indent=1))

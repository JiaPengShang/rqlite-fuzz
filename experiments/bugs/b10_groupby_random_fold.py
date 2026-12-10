"""B10: RANDOM() inside GROUP BY is rewritten to an integer literal. SQLite folds
`<literal> IS [NOT] NULL` to the integer 1 at parse time, and an integer constant
in GROUP BY means "group by result column 1". The rewritten statement therefore
groups differently (or fails), although the original one is valid and its
grouping does not depend on the random value.

Found by rqfuzz (masked differential oracle: status_mismatch on writes).
"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import Client, cluster, verdict  # noqa: E402

SETUP = ["CREATE TABLE t(a, b)", "INSERT INTO t VALUES (1, 'x'), (1, 'y'), (2, 'z')",
         "CREATE TABLE s(a, n)"]
WRITE = "INSERT INTO s SELECT a, count(*) FROM t GROUP BY (random() IS NOT NULL)"
FAIL = "INSERT INTO s SELECT avg(a), 0 FROM t GROUP BY a, (random() IS NOT NULL)"

ref = sqlite3.connect(":memory:")
for s in SETUP + [WRITE]:
    ref.execute(s)
expected = ref.execute("SELECT a, n FROM s ORDER BY a").fetchall()
try:
    ref.execute(FAIL)
    ref_fail = "ok"
except sqlite3.Error as e:
    ref_fail = f"error: {e}"

c = cluster("groupby", 4881)
try:
    L = Client(c.leader().url)
    for s in SETUP:
        L.execute([s])
    rewritten = L.raw("POST", "/db/sql", json=[WRITE]).json()["results"][0].get("rewritten")
    print("rewritten by rqlite:", rewritten)
    L.execute([WRITE])
    got = L.query(["SELECT a, n FROM s ORDER BY a"], level="strong").results[0].get("values")
    print("SQLite stores :", expected)
    print("rqlite stores :", got)
    verdict([list(r) for r in expected] == got, "INSERT ... GROUP BY (random() IS NOT NULL) stores the same rows as SQLite")
    r = L.execute([FAIL]).results[0]
    print("second statement on SQLite:", ref_fail, "| on rqlite:", r.get("error", "ok"))
    verdict(("error" in r) == ref_fail.startswith("error"), "INSERT ... GROUP BY a, (random() IS NOT NULL) has the same outcome")
finally:
    c.stop()

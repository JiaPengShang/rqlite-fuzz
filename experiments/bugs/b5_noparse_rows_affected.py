"""B5: with ?noparse (the documented work-around for statements rqlite cannot
parse) a statement with RETURNING reports the rows_affected of the *previous*
statement."""
from _common import Client, cluster, verdict

c = cluster("noparse", 4831, size=1)
L = Client(c.leader().url)
L.execute(["CREATE TABLE t(id INTEGER PRIMARY KEY, v)"])
for sql, n in [("INSERT INTO t(v) VALUES (1),(2),(3) RETURNING id", 3), ("INSERT INTO t(v) VALUES (4) RETURNING id", 1),
               ("UPDATE t SET v = v + 1 RETURNING id", 4), ("DELETE FROM t WHERE id > 2 RETURNING id", 2)]:
    r = L.execute([sql], noparse=True).results[0]
    verdict(r.get("rows_affected", 0) == n, f"{sql}: rows_affected={r.get('rows_affected', 0)}, SQLite changed {n} rows")
c.stop()

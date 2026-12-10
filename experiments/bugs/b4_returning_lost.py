"""B4: RETURNING rows are silently dropped when rqlite's parser cannot parse the
statement; the client gets rows_affected instead, with no error."""
from _common import Client, cluster, verdict

c = cluster("returning", 4821)
L = Client(c.leader().url)
L.execute(["CREATE TABLE t(id INTEGER PRIMARY KEY, amount INTEGER)"])
for sql in ["INSERT INTO t(amount) VALUES (1000) RETURNING id, amount",
            "INSERT INTO t(amount) VALUES (1_000) RETURNING id, amount",
            "INSERT INTO t(amount) SELECT group_concat(amount ORDER BY id) FROM t RETURNING id"]:
    r = L.execute([sql]).results[0]
    print(sql, "->", r)
    verdict("values" in r, "RETURNING rows are returned")
c.stop()

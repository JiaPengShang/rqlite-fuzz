"""B6: a result value of +Inf/-Inf makes the whole HTTP response fail with 500
(json: unsupported value). For a write with RETURNING the write is committed
anyway, so a client that retries on 500 applies it twice."""
from _common import Client, cluster, verdict

c = cluster("inf", 4841, size=1)
L = Client(c.leader().url)
L.execute(["CREATE TABLE t(v REAL)"])
r = L.query(["SELECT 1", "SELECT 1e999"])
verdict(r.status == 200, f"query with an infinite value: HTTP {r.status} {str(r.body)[:90]}")
r = L.execute(["INSERT INTO t VALUES (1) RETURNING v * 1e308 * 10"])
n = L.query(["SELECT count(*) FROM t"]).results[0]["values"][0][0]
verdict(r.status == 200 or n == 0, f"write answered HTTP {r.status}, but rows in table: {n}")
c.stop()

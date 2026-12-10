"""B7: rqlite's SQL printer rewrites `LIMIT <offset>, <count>` as
`LIMIT <offset> OFFSET <count>`, swapping the two. The re-printed SQL is what
gets executed whenever a statement is rewritten (e.g. it contains RANDOM()), so
writes copy the wrong rows and strong reads return the wrong rows."""
from _common import Client, cluster, verdict

c = cluster("limit", 4851)
L = Client(c.leader().url)
print(L.raw("POST", "/db/sql", json=["SELECT * FROM t LIMIT 1, 2"]).json()["results"][0])
L.execute(["CREATE TABLE src(id INTEGER PRIMARY KEY, v TEXT)",
           "INSERT INTO src(v) VALUES ('a'), ('b'), ('c'), ('d'), ('e')",
           "CREATE TABLE dst(v TEXT, token INTEGER)"])
L.execute(["INSERT INTO dst SELECT v, random() FROM src ORDER BY id LIMIT 1, 2"])
got = L.query(["SELECT v FROM dst"]).results[0]["values"]
verdict(got == [["b"], ["c"]], f"INSERT ... SELECT ... LIMIT 1, 2 copied {got} (SQLite: b, c)")
got = L.query(["SELECT v, random() IS NOT NULL FROM src ORDER BY id LIMIT 1, 2"], level="strong").results[0]["values"]
verdict(len(got) == 2, f"strong read with LIMIT 1, 2 returned {got}")
c.stop()

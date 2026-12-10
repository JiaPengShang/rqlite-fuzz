"""B2: digit separators (SQLite >= 3.46) are mis-tokenised by rqlite's SQL parser.
When rqlite rewrites a statement (it contains RANDOM()), the re-printed SQL turns
1_000 into `1 AS "_000"`, so a different value is stored on every node."""
from _common import Client, cluster, per_node, verdict

c = cluster("digit-sep", 4801)
L = Client(c.leader().url)
print(L.raw("POST", "/db/sql", json=["INSERT INTO ledger SELECT 1_000, random()"]).json()["results"][0])
L.execute(["CREATE TABLE ledger(amount INTEGER, nonce INTEGER)"])
L.execute(["INSERT INTO ledger SELECT 1_000, random()"])
vals = per_node(c, "SELECT amount FROM ledger")
print("stored amount per node:", vals)
verdict(all(v == [[1000]] for v in vals.values()), "INSERT ... SELECT 1_000, random() stores 1000")
w = L.query(["SELECT 1_000, random() IS NOT NULL"], level="weak").results[0]["values"]
s = L.query(["SELECT 1_000, random() IS NOT NULL"], level="strong").results[0]["values"]
verdict(w == s, f"weak and strong reads agree (weak={w}, strong={s})")
c.stop()

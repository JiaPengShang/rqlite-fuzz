"""B9: once a table holds the largest possible rowid (9223372036854775807),
SQLite chooses the rowid of the next INSERT at random
(https://www.sqlite.org/autoinc.html). rqlite replicates the INSERT statement,
so every node picks a different rowid and the replicas silently diverge.
Also happens for R-Tree tables (found by the SQLancer baseline that way)."""
from _common import Client, cluster, per_node, verdict

c = cluster("maxrowid", 4871)
L = Client(c.leader().url)
L.execute(["CREATE TABLE events(id INTEGER PRIMARY KEY, what TEXT)",
           "INSERT INTO events VALUES (9223372036854775807, 'sentinel')",
           "INSERT INTO events(what) VALUES ('login')"])
v = per_node(c, "SELECT id FROM events WHERE what = 'login'")
print("id of the 'login' row per node:", v)
verdict(len({str(x) for x in v.values()}) == 1, "replicas agree on the new rowid")
r = L.query(["SELECT id FROM events WHERE what = 'login'"], level="strong").results[0]["values"]
print("a client reading from the leader sees", r, "- after a leader change it would see another id")
c.stop()

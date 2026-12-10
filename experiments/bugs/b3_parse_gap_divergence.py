"""B3: when rqlite's parser cannot parse a statement that SQLite accepts, the
statement is replicated without rewriting RANDOM(), so every node stores a
different value. Two such constructs: aggregate ORDER BY (SQLite >= 3.44) and a
`temp.` schema qualifier (used by the documented TEMP-table pattern)."""
from _common import Client, cluster, per_node, verdict

c = cluster("gap", 4811)
L = Client(c.leader().url)
L.execute(["CREATE TABLE items(id INTEGER PRIMARY KEY, name TEXT)",
           "INSERT INTO items(name) VALUES ('a'), ('b'), ('c')",
           "CREATE TABLE summary(names TEXT, token INTEGER)",
           "CREATE TABLE users(name TEXT, api_key INTEGER)"])
L.execute(["INSERT INTO summary SELECT group_concat(name ORDER BY id), random() FROM items"])
v = per_node(c, "SELECT token FROM summary")
print("summary.token per node:", v)
verdict(len({str(x) for x in v.values()}) == 1, "aggregate ORDER BY + random(): replicas agree")
L.execute(["CREATE TEMP TABLE _vars AS SELECT 'erin' AS name",
           "INSERT INTO users SELECT name, random() FROM temp._vars",
           "DROP TABLE _vars"], transaction=True)
v = per_node(c, "SELECT api_key FROM users")
print("users.api_key per node:", v)
verdict(len({str(x) for x in v.values()}) == 1, "temp.<table> + random(): replicas agree")
c.stop()

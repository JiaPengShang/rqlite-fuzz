"""B8: a SQL-format backup (/db/backup?fmt=sql) of a database that contains a
virtual table with shadow tables (FTS5, FTS4, R*Tree) cannot be restored with
/db/load: the dump contains CREATE TABLE statements for the shadow tables,
which CREATE VIRTUAL TABLE has already created. The restore fails and the new
cluster stays empty."""
from _common import Client, cluster, verdict

src = cluster("vt-src", 4861, size=1)
dst = cluster("vt-dst", 4863, size=1)
S, D = Client(src.leader().url), Client(dst.leader().url)
for name, ddl, ins in [("docs", "CREATE VIRTUAL TABLE docs USING fts5(body)", "INSERT INTO docs(body) VALUES ('hello raft')"),
                       ("notes", "CREATE VIRTUAL TABLE notes USING fts4(body)", "INSERT INTO notes(body) VALUES ('hello raft')"),
                       ("boxes", "CREATE VIRTUAL TABLE boxes USING rtree(id, x0, x1)", "INSERT INTO boxes VALUES (1, 0, 10)")]:
    S.execute(["DROP TABLE IF EXISTS docs", "DROP TABLE IF EXISTS notes", "DROP TABLE IF EXISTS boxes", ddl, ins])
    D.execute([f"DROP TABLE IF EXISTS {name}"])
    dump = S.raw("GET", "/db/backup?fmt=sql").text
    r = D.raw("POST", "/db/load", data=dump.encode(), headers={"Content-Type": "text/plain"})
    n = D.query([f"SELECT count(*) FROM {name}"]).results[0]
    verdict("error" not in r.text and n.get("values") == [[1]],
            f"{ddl.split(' USING ')[1].split('(')[0]:6s} restore: load said {r.text[:110]!r}; restored: {n.get('values') or n.get('error')}")
src.stop(); dst.stop()

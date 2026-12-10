**Title:** SQL-format backup of a database with an FTS5/FTS4/R*Tree table cannot be restored with /db/load

**What version are you running?**
v10.9.1 (commit 70c921b4), SQLite 3.54.1, built from source. v10.9.0 behaves the same.

**What Operating System are you running?**
macOS 27.2.1 (arm64)

**Are you using Docker or Kubernetes to run rqlite?**
No

**Are you running a single node or a cluster?**
Single node (also seen on a 3-node cluster)

**What did you do?**

Created an FTS5 table, took a SQL backup, and loaded it into a new, empty node:

```bash
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '[
  "CREATE VIRTUAL TABLE docs USING fts5(body)",
  "INSERT INTO docs(body) VALUES('\''hello raft'\'')"
]'
curl 'localhost:4001/db/backup?fmt=sql' -o backup.sql
# start a second, empty, standalone node on :4031
rqlited -node-id 2 -http-addr localhost:4031 -raft-addr localhost:4032 new-node &
curl -XPOST 'localhost:4031/db/load' -H 'Content-Type: text/plain' --data-binary @backup.sql
```

**What did you expect to happen?**
The `docs` table, with its row, restored on the new node.

**What happened instead?**

```
{"results":[{"error":"table 'docs_config' already exists",...}]}
```

and the new node has no `docs` table (`no such table: docs`). The dump looks like this:

```
CREATE VIRTUAL TABLE docs USING fts5(body);
INSERT INTO "docs" VALUES('hello raft');
CREATE TABLE 'docs_config'(k PRIMARY KEY, v) WITHOUT ROWID;   <-- already created by CREATE VIRTUAL TABLE
INSERT INTO "docs_config" VALUES('version',4);
CREATE TABLE 'docs_content'(id INTEGER PRIMARY KEY, c0);
...
```

[`Conn.Dump()`](https://github.com/rqlite/rqlite/blob/70c921b49571aa8c0a0a31d373e20857fb29f5df/db/conn.go#L609-L658) writes a `CREATE TABLE` plus `INSERT`s for every [`type='table'` entry in `sqlite_master`](https://github.com/rqlite/rqlite/blob/70c921b49571aa8c0a0a31d373e20857fb29f5df/db/state.go#L602), and that includes the virtual table's shadow tables. `CREATE VIRTUAL TABLE` has already created those shadow tables, so the load fails. Skipping the `CREATE TABLE`s alone would not be enough: the shadow-table `INSERT`s would then fail with `UNIQUE constraint failed`, because `CREATE VIRTUAL TABLE` and `INSERT INTO "docs"` have already filled those tables.

The same happens with FTS4 (`table 'notes_content' already exists`) and R*Tree (`table "boxes_node" already exists`).

**Suggestion**
The sqlite3 shell's `.dump` handles this case. It registers the virtual table with `PRAGMA writable_schema=ON; INSERT INTO sqlite_schema(...) VALUES('table','docs','docs',0,'CREATE VIRTUAL TABLE ...')`, then dumps only the shadow tables (`CREATE TABLE IF NOT EXISTS 'docs_data' ...` plus their rows), not the virtual table's own rows. Alternatively, shadow tables can be identified with `PRAGMA table_list` (`type = 'shadow'`).

Binary backups (`/db/backup` without `fmt=sql`) are not affected.

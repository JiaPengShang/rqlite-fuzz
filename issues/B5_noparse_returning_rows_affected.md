**Title:** With `?noparse`, a statement with RETURNING reports the previous statement's `rows_affected`

**What version are you running?**
v10.9.0 (commit af38b395), SQLite 3.54.1, rqlite/go-sqlite3 v1.58.0

**What Operating System are you running?**
macOS 27.2.1 (arm64)

**Are you using Docker or Kubernetes to run rqlite?**
No

**Are you running a single node or a cluster?**
Single node

**What did you do?**

```bash
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '["CREATE TABLE t(id INTEGER PRIMARY KEY, v)"]'
for s in "INSERT INTO t(v) VALUES(1),(2),(3) RETURNING id" "INSERT INTO t(v) VALUES(4) RETURNING id" \
         "UPDATE t SET v = v + 1 RETURNING id" "DELETE FROM t WHERE id > 2 RETURNING id"; do
  curl -XPOST 'localhost:4001/db/execute?noparse' -H 'Content-Type: application/json' -d "[\"$s\"]"
done
```

**What did you expect to happen?**
`rows_affected` of 3, 1, 4 and 2. That's the number of rows each statement changed, and all the changes are applied.

**What happened instead?**

```
INSERT ... VALUES(1),(2),(3) RETURNING id   {"results":[{"last_insert_id":3}]}                    <- rows_affected missing (0)
INSERT ... VALUES(4) RETURNING id           {"results":[{"last_insert_id":4,"rows_affected":3}]}  <- previous statement's count
UPDATE t SET v = v + 1 RETURNING id         {"results":[{"last_insert_id":4,"rows_affected":1}]}
DELETE FROM t WHERE id > 2 RETURNING id     {"results":[{"last_insert_id":4,"rows_affected":4}]}
```

With `noparse`, rqlite doesn't know the statement has a RETURNING clause, so it runs it through the exec path. In go-sqlite3, `_sqlite3_step_row_internal` reads `sqlite3_changes()` right after the first `sqlite3_step()`. For a statement with RETURNING, that first step returns `SQLITE_ROW` (the changes are already made), but SQLite updates the change counter only when the statement finishes. So the value read is the count left over from the previous statement. Stepping the statement to `SQLITE_DONE` (or reading `sqlite3_changes()` only after it has been reset) should give the right count.

The same wrong count is returned when the parser fails on a RETURNING statement without `noparse` (the case discussed in #2394 / #2395), because that also goes through the exec path.

This looks related to #3127, but that issue is about statements which change no rows, while the statements here do change rows.

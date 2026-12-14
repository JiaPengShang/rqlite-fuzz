**Title:** Some integers in a DATETIME column make queries fail with "Time.MarshalText: year outside of range [0,9999]", e.g. millisecond timestamps from 1978-2001

**What version are you running?**
v10.10.0 (commit e52b6e5c), SQLite 3.54.1, built from source. v10.9.0 and v10.9.1 behave the same.

**What Operating System are you running?**
macOS 27.2.1 (arm64)

**Are you using Docker or Kubernetes to run rqlite?**
No

**Are you running a single node or a cluster?**
Single node (same result on a 3-node cluster)

**What did you do?**

Store dates as millisecond Unix timestamps (e.g. from JavaScript's `Date.getTime()`) in a DATETIME column. On a new node:

```bash
rqlited -node-id 1 data &
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '["CREATE TABLE people(id INTEGER PRIMARY KEY, name TEXT, born DATETIME)"]'
# 2001-11-11
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '["INSERT INTO people(name, born) VALUES('\''Ann'\'', 1005436800000)"]'
# 1985-06-15
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '["INSERT INTO people(name, born) VALUES('\''Bob'\'', 487641600000)"]'
curl -G 'localhost:4001/db/query' --data-urlencode 'q=SELECT * FROM people'
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '["INSERT INTO people(name, born) VALUES('\''Carl'\'', 487641600000) RETURNING id, born"]'
curl -G 'localhost:4001/db/query' --data-urlencode 'q=SELECT count(*) FROM people'
```

**What did you expect to happen?**
`SELECT * FROM people` returns both rows, and `INSERT ... RETURNING` returns the new row. If a value can't be formatted as a timestamp, only that value is affected, e.g. it is returned as the integer that was stored.

**What happened instead?**
The inserts of Ann and Bob succeed, but after that (last three commands):

```
{"results":[{"error":"Time.MarshalText: year outside of range [0,9999]","error_v2":{"message":"Time.MarshalText: year outside of range [0,9999]"}}]}
{"results":[{"error":"Time.MarshalText: year outside of range [0,9999]","error_v2":{"message":"Time.MarshalText: year outside of range [0,9999]"}}]}
{"results":[{"columns":["count(*)"],"types":["integer"],"values":[[3]]}]}
```

- Any query whose result contains Bob's `born` value fails as a whole, so Ann's row isn't returned either.
- `INSERT ... RETURNING` returns an error although the row was inserted (the count is 3). A client that retries inserts the row a second time.

Cause:

- For an integer in a DATETIME, DATE or TIMESTAMP column, [go-sqlite3](https://github.com/rqlite/go-sqlite3/blob/43e5f0e37b8ac7b0bb927473f6435f473000fd0d/sqlite3.go#L3235-L3243) assumes milliseconds only above 1e12, and seconds otherwise. Millisecond timestamps between 1978-01-11 and 2001-09-09 are below 1e12, so they are read as seconds. 487641600000 becomes the year 17422.
- [`normalizeRowParameters()`](https://github.com/rqlite/rqlite/blob/e52b6e5cc33864d30ff67526053c3a51c791724b/db/db.go#L1391-L1395) then calls `MarshalText()`, which returns an error for years outside 0-9999, and that error fails the whole result.

`normalizeCDCValues()` makes the same call, so CDC may be affected too (not tested).

#1658 is also about the DATETIME conversion, but there the returned value differs. Here the query fails.

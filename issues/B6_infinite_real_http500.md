**Title:** An infinite REAL value in a result makes the whole response HTTP 500, even though the write was committed

**What version are you running?**
v10.9.1 (commit 70c921b4), SQLite 3.54.1, built from source. v10.9.0 behaves the same.

**What Operating System are you running?**
macOS 27.2.1 (arm64)

**Are you using Docker or Kubernetes to run rqlite?**
No

**Are you running a single node or a cluster?**
Single node

**What did you do?**

SQLite produces `Inf` for overflowing REAL arithmetic (e.g. `1e308 * 10`, or a literal such as `1e999`). On a new node:

```bash
rqlited -node-id 1 data &
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '["CREATE TABLE t(v REAL)"]'
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '["INSERT INTO t(v) VALUES(1e308 * 10) RETURNING v"]'
curl -G 'localhost:4001/db/query' --data-urlencode 'q=SELECT count(*) FROM t'
curl -G 'localhost:4001/db/query' --data-urlencode 'q=SELECT v FROM t'
```

**What did you expect to happen?**
A normal response for both the write and the read. CDC already handles such values by encoding them as `"Infinity"` and `"-Infinity"` (#2963, [`floatValue()`](https://github.com/rqlite/rqlite/blob/70c921b49571aa8c0a0a31d373e20857fb29f5df/cdc/json/marshal.go#L129-L140)). The HTTP API could do the same.

**What happened instead?**

```
json: error calling MarshalJSON for type *http.DBResults: json: unsupported value: +Inf      [HTTP 500]
{"results":[{"columns":["count(*)"],"types":["integer"],"values":[[1]]}]}
json: error calling MarshalJSON for type *http.DBResults: json: unsupported value: +Inf      [HTTP 500]
```

- The `INSERT ... RETURNING` was committed, but the client got HTTP 500. A client that retries on 5xx inserts the row a second time.
- Any later query that touches the value fails as a whole with 500, including the other statements in the same request, so the table can't be read through the HTTP API. The value doesn't have to be stored: a `SELECT sum(v)` that overflows fails the same way.

[`Service.writeResponse()`](https://github.com/rqlite/rqlite/blob/70c921b49571aa8c0a0a31d373e20857fb29f5df/http/service.go#L2073-L2094) passes the error from `json.Marshal` straight to `http.Error`. (NaN cannot occur, because SQLite turns NaN into NULL.)

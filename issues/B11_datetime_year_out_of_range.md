**Title:** A DATETIME value with a year above 9999 is accepted, then every query returning that column fails with "Time.MarshalText: year outside of range [0,9999]"

**What version are you running?**
v10.9.0 (commit af38b395), SQLite 3.54.1

**What Operating System are you running?**
macOS 27.2.1 (arm64)

**Are you using Docker or Kubernetes to run rqlite?**
No

**Are you running a single node or a cluster?**
Single node (same result on a 3-node cluster)

**What did you do?**

```bash
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '["CREATE TABLE events(id INTEGER PRIMARY KEY, at DATETIME, note TEXT)", "INSERT INTO events(at, note) VALUES (1700000000, '"'normal row'"')"]'
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '["INSERT INTO events(at, note) VALUES (253402300800, '"'year 10000'"')"]'
curl -G 'localhost:4001/db/query' --data-urlencode 'q=SELECT * FROM events'
curl -G 'localhost:4001/db/query' --data-urlencode 'q=SELECT count(*) FROM events'
```

**What did you expect to happen?**
Either the INSERT is rejected, or `SELECT * FROM events` returns both rows (with the out-of-range value returned in some other form, e.g. as the original integer).

**What happened instead?**
The INSERT succeeds, and afterwards every query that returns the `at` column fails, including for the row that was fine before:

```
{"results":[{"last_insert_id":2,"rows_affected":1}]}
{"results":[{"error":"Time.MarshalText: year outside of range [0,9999]","error_v2":{"message":"Time.MarshalText: year outside of range [0,9999]"}}]}
{"results":[{"columns":["count(*)"],"types":["integer"],"values":[[2]]}]}
```

253402300800 is 10000-01-01T00:00:00Z as a Unix timestamp; 253402300799 (9999-12-31T23:59:59Z) works. The driver turns the DATETIME column's integer into a `time.Time`, and `normalizeRowParameters` in `db/db.go` formats it with `time.Time.MarshalText()`, which only supports years 0–9999. The error then fails the whole result. `normalizeCDCValues` uses the same call, so CDC events for such rows would presumably fail as well (not tested).

This is related to the DATETIME conversion discussed in #1658, but the effect is different: there the returned value changes, here the rows can't be read at all through the API. Falling back to the raw value when `MarshalText` fails would avoid this.

This was found by a differential fuzzer that compares rqlite's results with SQLite's.

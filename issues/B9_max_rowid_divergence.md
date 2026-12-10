**Title:** Replicas silently diverge when a table's largest rowid has been used (SQLite then picks rowids at random)

**What version are you running?**
v10.9.0 (commit af38b395), SQLite 3.54.1, built from source

**What Operating System are you running?**
macOS 27.2.1 (arm64)

**Are you using Docker or Kubernetes to run rqlite?**
No

**Are you running a single node or a cluster?**
3-node cluster on one machine

**What did you do?**

Once a table holds the largest possible rowid (9223372036854775807), SQLite chooses the rowid of the next `INSERT` without an explicit rowid *at random* (https://www.sqlite.org/autoinc.html, "The ROWID chosen for the new row is ... the database engine starts picking positive candidate ROWIDs at random"). Each node executes the replicated statement independently, so each node picks a different random rowid.

```bash
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '[
  "CREATE TABLE events(id INTEGER PRIMARY KEY, what TEXT)",
  "INSERT INTO events VALUES(9223372036854775807, '\''sentinel'\'')",
  "INSERT INTO events(what) VALUES('\''login'\'')"
]'
# then on every node:
curl -G 'localhost:4001/db/query?level=none' --data-urlencode "q=SELECT id FROM events WHERE what='login'"
curl -G 'localhost:4011/db/query?level=none' --data-urlencode "q=SELECT id FROM events WHERE what='login'"
curl -G 'localhost:4021/db/query?level=none' --data-urlencode "q=SELECT id FROM events WHERE what='login'"
```

**What did you expect to happen?**
The same row (same `id`) on every node, like the other non-deterministic cases rqlite handles (`RANDOM()`, `CURRENT_TIMESTAMP`).

**What happened instead?**
Every node stored the row under a different rowid:

```
node :4001  {"results":[{"columns":["id","what"],...,"values":[[2253873641766967025,"login"]]}]}
node :4011  {"results":[{"columns":["id","what"],...,"values":[[2689863945962504221,"login"]]}]}
node :4021  {"results":[{"columns":["id","what"],...,"values":[[1694970619306118690,"login"]]}]}
```

The write response reported `last_insert_id: 2253873641766967025` (the leader's value). After a leader change, or when reading from a follower, the client sees a different id for the same row, and later statements such as `UPDATE events SET ... WHERE id = 2253873641766967025` change the row on one node only, so the divergence spreads.

The rowid does not have to be inserted explicitly. Any value that converts to the maximum works, e.g. an R*Tree insert with an id of `1e500`:

```sql
CREATE VIRTUAL TABLE rt USING rtree(id, x0, x1);
INSERT INTO rt(id, x0, x1) VALUES (1e500, 0, 1);   -- id becomes 9223372036854775807
INSERT INTO rt(x0, x1) VALUES (2, 3);              -- random id, different on each node
```

(This is how we first hit it: a SQLancer-generated workload made the replicas of an R*Tree table diverge. Replaying that workload on a fresh cluster reproduced it every time, and it reduces to the statements above.)

**Notes**
- The non-deterministic functions page (https://rqlite.io/docs/api/non-deterministic/) does not mention this case.
- Related: #3092 (pinning SQLite's random numbers with a VFS) might also cover this, if the pinned value is also used when SQLite picks a rowid.
- Possible handling: when a write would allocate a rowid while the table's maximum rowid is already 9223372036854775807, either reject it, or have the leader resolve the rowid and replicate it explicitly. At a minimum, it would be good to document the behaviour.

Found with a differential fuzzer we are building for rqlite.

**Title:** `PRAGMA locking_mode=EXCLUSIVE` is accepted and the next write makes every node exit

**What version are you running?**
v10.9.0 (commit af38b395), SQLite 3.54.1

**What Operating System are you running?**
macOS 27.2.1 (arm64)

**Are you using Docker or Kubernetes to run rqlite?**
No

**Are you running a single node or a cluster?**
3-node cluster (also happens on a single node)

**What did you do?**

```bash
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '["CREATE TABLE t(a)"]'
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '["PRAGMA locking_mode=EXCLUSIVE"]'
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '["INSERT INTO t VALUES(1)"]'
```

**What did you expect to happen?**
The pragma rejected like `journal_mode=...`, `synchronous=...` and `wal_checkpoint` are (`disallowed pragma`). Or, failing that, the write fails with an error.

**What happened instead?**
The pragma is accepted (`{"results":[{}]}`). The `INSERT` request gets no response, and **all three nodes exit**:

```
[store] ... fatal error applying command at index 7 - aborting to prevent divergence between nodes: database is locked
```

(the same line in each node's log). The cluster is unavailable until the nodes are restarted by hand.

`locking_mode` is not in `breakingPragmasAssignment` in db/state.go, so `IsBreakingPragma` lets it through. Once the write connection holds the exclusive lock, the next apply fails with `database is locked`. That error is classified as a `FatalError`, so the FSM aborts on every node. Adding `locking_mode` to the assignment list (so the read-only form `PRAGMA locking_mode` still works) seems to be enough.

Found by running SQLancer-generated SQLite workloads against an rqlite cluster (the statement appears in SQLancer's SQLite generator). The reproduction script is available on request.

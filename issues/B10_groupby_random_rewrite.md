**Title:** Rewriting RANDOM() inside GROUP BY changes the grouping: `GROUP BY (random() IS NOT NULL)` becomes "group by column 1"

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
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '["CREATE TABLE t(a, b)", "INSERT INTO t VALUES (1, '"'x'"'), (1, '"'y'"'), (2, '"'z'"')", "CREATE TABLE s(a, n)"]'
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '["INSERT INTO s SELECT a, count(*) FROM t GROUP BY (random() IS NOT NULL)"]'
curl -G 'localhost:4001/db/query' --data-urlencode 'q=SELECT * FROM s'
curl -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '["INSERT INTO s SELECT avg(a), 0 FROM t GROUP BY a, (random() IS NOT NULL)"]'
```

**What did you expect to happen?**
The same as SQLite: `random() IS NOT NULL` is always true, so the first INSERT puts all rows in one group and stores `(1, 3)`; the second INSERT succeeds.

```
$ sqlite3 :memory: "CREATE TABLE t(a, b); INSERT INTO t VALUES (1,'x'),(1,'y'),(2,'z'); CREATE TABLE s(a, n);
  INSERT INTO s SELECT a, count(*) FROM t GROUP BY (random() IS NOT NULL); SELECT * FROM s;
  INSERT INTO s SELECT avg(a), 0 FROM t GROUP BY a, (random() IS NOT NULL); SELECT 'second insert ok';"
1|3
second insert ok
```

**What happened instead?**
rqlite stores `[1,2],[2,1]`, and the second INSERT fails:

```
{"results":[{"columns":["a","n"],"types":["integer","integer"],"values":[[1,2],[2,1]]}]}
{"results":[{"error":"aggregate functions are not allowed in the GROUP BY clause", ...}]}
```

`/db/sql` shows the rewrite:

```
INSERT INTO "s" SELECT "a", count(*) FROM "t" GROUP BY (1378468241030402898 NOT NULL)
```

The rewrite looks equivalent, but SQLite folds `<literal> IS NOT NULL` and `<literal> IS NULL` into the integer 1 or 0 while parsing, and an integer constant in GROUP BY refers to a result column. So the rewritten statement means `GROUP BY 1`: it groups by the first result column, or fails when that column is an aggregate. With `IS NULL` it becomes `GROUP BY 0`, which fails with `1st GROUP BY term out of range`. You can see the folding in plain SQLite (3.54.0):

```
GROUP BY (5 IS NOT NULL)                   -- same result as GROUP BY 1
GROUP BY (+5 IS NOT NULL), (-5 IS NOT NULL) -- also folded
GROUP BY (5 IS NULL)                       -- error: 1st GROUP BY term out of range
GROUP BY (CAST(5 AS INTEGER) IS NOT NULL)  -- not folded: one group, as with random()
```

RANDOM() in ORDER BY is already left alone by the rewriter. Doing the same for GROUP BY, or substituting an expression that SQLite does not fold (such as `CAST(<value> AS INTEGER)`) instead of a bare literal, would keep the original meaning. Reads at `level=strong` are rewritten as well and behave the same way.

This was found by a differential fuzzer that compares rqlite's results with SQLite's for statements whose value does not depend on the random number.

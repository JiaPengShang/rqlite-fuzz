#!/bin/bash
# B5: with ?noparse, a statement with RETURNING reports the previous statement's rows_affected.
. "$(dirname "$0")/_cluster.sh"; start_cluster 1
x '["CREATE TABLE t(id INTEGER PRIMARY KEY, v)"]'
for s in "INSERT INTO t(v) VALUES(1),(2),(3) RETURNING id" "INSERT INTO t(v) VALUES(4) RETURNING id" \
         "UPDATE t SET v = v + 1 RETURNING id" "DELETE FROM t WHERE id > 2 RETURNING id"; do
  printf '%-50s ' "$s"
  curl -s -XPOST 'localhost:4001/db/execute?noparse' -H 'Content-Type: application/json' -d "[\"$s\"]"; echo
done

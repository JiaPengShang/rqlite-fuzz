#!/bin/bash
# B6: an infinite REAL in a result set makes the response an HTTP 500, even for committed writes.
. "$(dirname "$0")/_cluster.sh"; start_cluster 1
x '["CREATE TABLE t(v REAL)"]'
curl -s -w ' [HTTP %{http_code}]\n' -XPOST 'localhost:4001/db/execute' -H 'Content-Type: application/json' -d '["INSERT INTO t(v) VALUES(1e308 * 10) RETURNING v"]'
curl -s -G 'localhost:4001/db/query' --data-urlencode 'q=SELECT count(*) FROM t'; echo
curl -s -w ' [HTTP %{http_code}]\n' -G 'localhost:4001/db/query' --data-urlencode 'q=SELECT v FROM t'

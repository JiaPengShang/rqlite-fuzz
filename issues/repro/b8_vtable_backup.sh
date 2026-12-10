#!/bin/bash
# B8: SQL backup of a database with an FTS5 table cannot be loaded into a new node.
. "$(dirname "$0")/_cluster.sh"; start_cluster 1
x '["CREATE VIRTUAL TABLE docs USING fts5(body)", "INSERT INTO docs(body) VALUES('\''hello raft'\'')"]'
curl -s 'localhost:4001/db/backup?fmt=sql' -o "$DIR/backup.sql"
echo "--- backup.sql"; cat "$DIR/backup.sql"
"$RQ" -node-id 9 -http-addr localhost:4031 -raft-addr localhost:4032 "$DIR/new" > "$DIR/new.log" 2>&1 & PIDS+=($!)
for _ in $(seq 1 100); do curl -sf localhost:4031/readyz > /dev/null && break; sleep 0.1; done
echo "--- load into a new, empty node"
curl -s -XPOST 'localhost:4031/db/load' -H 'Content-Type: text/plain' --data-binary @"$DIR/backup.sql"; echo
curl -s -G 'localhost:4031/db/query' --data-urlencode 'q=SELECT * FROM docs'; echo

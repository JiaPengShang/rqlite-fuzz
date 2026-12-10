#!/bin/bash
# B1: PRAGMA locking_mode=EXCLUSIVE is accepted; the next write makes every node exit.
. "$(dirname "$0")/_cluster.sh"; start_cluster 3
x '["CREATE TABLE t(a)"]'
x '["PRAGMA locking_mode=EXCLUSIVE"]'
x '["INSERT INTO t VALUES(1)"]'
sleep 2
for p in 4001 4011 4021; do printf "node :%s  " $p; curl -s -m 2 "localhost:$p/readyz" || echo "(not reachable)"; done
grep -h "fatal error applying command" "$DIR"/node*.log

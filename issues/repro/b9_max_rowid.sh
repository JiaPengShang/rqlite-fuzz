#!/bin/bash
# B9: after the largest rowid has been used, SQLite picks the next rowid at random.
. "$(dirname "$0")/_cluster.sh"; start_cluster 3
x '["CREATE TABLE events(id INTEGER PRIMARY KEY, what TEXT)",
    "INSERT INTO events VALUES(9223372036854775807, '\''sentinel'\'')",
    "INSERT INTO events(what) VALUES('\''login'\'')"]'
sleep 1
each "SELECT id, what FROM events WHERE what='login'"

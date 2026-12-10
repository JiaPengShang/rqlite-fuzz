#!/bin/bash
# B11: a DATETIME value whose year is above 9999 is accepted, after which every
# query returning that column fails (Time.MarshalText: year outside of range).
. "$(dirname "$0")/_cluster.sh"; start_cluster 1
x '["CREATE TABLE events(id INTEGER PRIMARY KEY, at DATETIME, note TEXT)", "INSERT INTO events(at, note) VALUES (1700000000, '"'normal row'"')"]'
curl -s -G 'localhost:4001/db/query' --data-urlencode 'q=SELECT * FROM events'; echo
x '["INSERT INTO events(at, note) VALUES (253402300800, '"'year 10000'"')"]'
curl -s -G 'localhost:4001/db/query' --data-urlencode 'q=SELECT * FROM events'; echo
curl -s -G 'localhost:4001/db/query' --data-urlencode 'q=SELECT count(*) FROM events'; echo

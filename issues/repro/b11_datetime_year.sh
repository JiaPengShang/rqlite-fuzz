#!/bin/bash
# B11: a millisecond timestamp from 1978-2001 in a DATETIME column is read as
# seconds (year > 9999), and every query whose result contains it fails.
. "$(dirname "$0")/_cluster.sh"; start_cluster 1
x '["CREATE TABLE people(id INTEGER PRIMARY KEY, name TEXT, born DATETIME)"]'
# 2001-11-11 and 1985-06-15 as millisecond Unix timestamps, e.g. from JavaScript's Date.getTime()
x '["INSERT INTO people(name, born) VALUES('\''Ann'\'', 1005436800000)"]'
x '["INSERT INTO people(name, born) VALUES('\''Bob'\'', 487641600000)"]'
curl -s -G 'localhost:4001/db/query' --data-urlencode 'q=SELECT * FROM people'; echo
x '["INSERT INTO people(name, born) VALUES('\''Carl'\'', 487641600000) RETURNING id, born"]'
curl -s -G 'localhost:4001/db/query' --data-urlencode 'q=SELECT count(*) FROM people'; echo
curl -s -G 'localhost:4001/db/query' --data-urlencode 'q=SELECT name, CAST(born AS INTEGER) AS born FROM people'; echo

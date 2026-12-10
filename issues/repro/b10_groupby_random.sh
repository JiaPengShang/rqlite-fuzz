#!/bin/bash
# B10: RANDOM() in GROUP BY is rewritten to a literal, and SQLite folds
# `<literal> IS NOT NULL` to the integer 1, i.e. "group by result column 1".
. "$(dirname "$0")/_cluster.sh"; start_cluster 1
x '["CREATE TABLE t(a, b)", "INSERT INTO t VALUES (1, '"'x'"'), (1, '"'y'"'), (2, '"'z'"')", "CREATE TABLE s(a, n)"]'
curl -s -XPOST 'localhost:4001/db/sql' -H 'Content-Type: application/json' -d '["INSERT INTO s SELECT a, count(*) FROM t GROUP BY (random() IS NOT NULL)"]'; echo
x '["INSERT INTO s SELECT a, count(*) FROM t GROUP BY (random() IS NOT NULL)"]'
curl -s -G 'localhost:4001/db/query' --data-urlencode 'q=SELECT * FROM s'; echo
x '["INSERT INTO s SELECT avg(a), 0 FROM t GROUP BY a, (random() IS NOT NULL)"]'
echo "--- the same statements in sqlite3:"
sqlite3 :memory: "CREATE TABLE t(a, b); INSERT INTO t VALUES (1,'x'),(1,'y'),(2,'z'); CREATE TABLE s(a, n);
INSERT INTO s SELECT a, count(*) FROM t GROUP BY (random() IS NOT NULL); SELECT * FROM s;
INSERT INTO s SELECT avg(a), 0 FROM t GROUP BY a, (random() IS NOT NULL); SELECT 'second insert ok';"

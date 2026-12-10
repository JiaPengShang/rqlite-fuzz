"""B11: a DATETIME column accepts an integer timestamp whose year is above 9999,
but afterwards every query that returns this column fails as a whole with
"Time.MarshalText: year outside of range [0,9999]" (db/db.go converts DATETIME
values with time.Time.MarshalText). The write succeeds; the valid rows in the
same table can no longer be read through the HTTP API either.

Found by rqfuzz (masked differential oracle: status_mismatch on reads).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import Client, cluster, verdict  # noqa: E402

c = cluster("datetime", 4885, size=1)
try:
    L = Client(c.leader().url)
    L.execute(["CREATE TABLE events(id INTEGER PRIMARY KEY, at DATETIME, note TEXT)",
               "INSERT INTO events(at, note) VALUES (1700000000, 'normal row')"])
    print("before:", L.query(["SELECT * FROM events"]).results[0])
    w = L.execute(["INSERT INTO events(at, note) VALUES (253402300800, 'year 10000')"]).results[0]
    print("insert year-10000 timestamp:", w)
    r = L.query(["SELECT * FROM events"]).results[0]
    print("after :", r)
    n = L.query(["SELECT count(*) FROM events"]).results[0].get("values")
    print("count(*):", n)
    verdict("error" not in r, "rows are still readable after the write was accepted")
finally:
    c.stop()

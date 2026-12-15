Completed rounds: rqfuzz=3, noguide=3, plain=3, sqlancer=3

### Statement coverage after 30 minutes (mean ± std)

| Configuration | Coverage % | Statements covered | vs. baseline | Statements executed | Time to reach the baseline's final coverage |
|---|---|---|---|---|---|
| rqfuzz (full) | 45.82 ± 0.08 | 8298 ± 14 | 2.12× | 85956 ± 3998 | ≤ 4 s |
| rqfuzz−guidance | 45.85 ± 0.04 | 8303 ± 8 | 2.12× | 129323 ± 7794 | ≤ 4 s |
| rqfuzz−aware | 32.67 ± 0.04 | 5916 ± 7 | 1.51× | 180953 ± 6375 | ≤ 4 s |
| SQLancer (baseline) | 21.59 ± 0.06 | 3909 ± 10 | 1.00× | 1027138 ± 74550 | — |

Statements executed: for SQLancer, the writes and reads it issued; for rqfuzz, the statements run in episodes. Coverage is sampled about every 3 s; the time to reach the baseline's final coverage is that of the slowest of the 3 rounds.

Episodes skipped because the reference SQLite timed out, summed over 3 rounds: rqfuzz=0, noguide=0, plain=0, sqlancer=0

### Coverage by component (%, mean over rounds)

| Component | Statements | rqfuzz (full) | rqfuzz−guidance | rqfuzz−aware | SQLancer (baseline) |
|---|---|---|---|---|---|
| SQL parser (rqlite/sql) | 4899 | 60.6 | 60.6 | 39.3 | 0.1 |
| SQL rewriting (command/sql) | 145 | 90.3 | 90.3 | 57.2 | 15.2 |
| Command encoding (command/*) | 1208 | 28.3 | 28.6 | 19.7 | 19.0 |
| Database layer (db/*) | 2051 | 53.4 | 53.4 | 43.2 | 42.5 |
| Store and Raft (store/*) | 1927 | 47.4 | 47.5 | 31.9 | 32.6 |
| Snapshots (snapshot/*) | 1736 | 51.7 | 51.7 | 38.2 | 38.4 |
| HTTP API (http/*) | 1369 | 46.9 | 47.0 | 32.3 | 30.8 |
| Cluster transport (cluster/tcp/proxy/queue) | 1742 | 39.6 | 39.5 | 27.3 | 27.3 |

### Bugs found by each configuration (median time to first detection; rounds that found it in parentheses)

| Bug | rqfuzz (full) | rqfuzz−guidance | rqfuzz−aware | SQLancer (baseline) |
|---|---|---|---|---|
| B1 | — | — | — | 53s (3/3) |
| B2 | 3.0min (2/3) | 2.1min (3/3) | 8.4min (2/3) | — |
| B3 | 17s (3/3) | 15s (3/3) | 7.9min (1/3) | — |
| B4 | 2s (3/3) | 3s (3/3) | 14s (3/3) | — |
| B5 | 2s (3/3) | 3s (3/3) | — | — |
| B6 | 8.2min (3/3) | 2.5min (3/3) | 31s (3/3) | 55s (3/3) |
| B7 | 16s (3/3) | 88s (3/3) | — | — |
| B8 | 27.0min (3/3) | 3.8min (3/3) | — | — |
| B9 | 23.7min (3/3) | 13.9min (2/3) | 14.8min (1/3) | 17.2min (3/3) |
| B10 | 4.8min (3/3) | 3.8min (3/3) | — | — |
| B11 | 3.7min (2/3) | 3.2min (3/3) | 2.2min (3/3) | — |
| Total (distinct) | 10 | 10 | 6 | 3 |

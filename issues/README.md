# Findings and upstream status

The findings came from fuzzing rqlite v10.9.0 (commit `af38b395`). They were retested on v10.9.1 and v10.10.0 before filing.

Each finding has two reproductions:
- a minimal Python script in `experiments/bugs/b*.py`, which runs against a 3-node cluster;
- a curl version in `issues/repro/*.sh`, verified against the uninstrumented `bin/rqlited`.

Before filing, each finding was checked for duplicates on 2026-12-09:
- a search of rqlite's GitHub issues and pull requests;
- a full-text search of the rqlite documentation (the rqlite.io repository).

## Reported upstream

| ID | Bug | Severity | Found by | Report | Fix |
|---|---|---|---|---|---|
| B8 | An SQL-format backup of a database with an FTS5, FTS4 or R*Tree table cannot be restored with `/db/load`: the shadow tables are created twice | Medium-high: backup cannot be restored | rqfuzz (backup round-trip oracle) | [rqlite#3131](https://github.com/rqlite/rqlite/issues/3131) | [#3132](https://github.com/rqlite/rqlite/pull/3132), released in v10.10.0 |
| B6 | An infinite REAL value in a result makes the whole HTTP response a 500 even though the write was committed. After that, every query that reads the column also returns a 500 | Medium | rqfuzz and the SQLancer baseline | [rqlite#3135](https://github.com/rqlite/rqlite/issues/3135) | [#3136](https://github.com/rqlite/rqlite/pull/3136), released in v10.10.0 |
| B11 | Writing an integer timestamp with a year above 9999 into a DATETIME column makes every later query that returns the column fail (`Time.MarshalText`). Millisecond timestamps trigger it too | Medium | rqfuzz (masked differential) | [rqlite#3142](https://github.com/rqlite/rqlite/issues/3142) | [#3143](https://github.com/rqlite/rqlite/pull/3143), released in v10.10.1 |

The rqlite changelog credits the B8 and B11 reports. Drafts: `B8_virtual_table_sql_backup.md`, `B6_infinite_real_http500.md`, `B11_datetime_year_out_of_range.md`.

## Drafted, not filed

| ID | Bug | Severity | Found by | Draft | Why not filed |
|---|---|---|---|---|---|
| B9 | Once a table has used the largest possible rowid, SQLite picks the next rowid at random. Each replica picks a different one, so the replicas silently diverge | High: data inconsistency | SQLancer baseline (R*Tree workload), minimised with delta debugging | `B9_max_rowid_divergence.md` | Listed as a known gap in the design notes of [#3134](https://github.com/rqlite/rqlite/pull/3134). Related to [#3092](https://github.com/rqlite/rqlite/issues/3092), which proposes a VFS that pins SQLite's random numbers |
| B1 | `PRAGMA locking_mode=EXCLUSIVE` is accepted, and the next write makes every node exit with a fatal error | High: the whole cluster goes down | SQLancer baseline | `B1_locking_mode_exclusive.md` | Not yet filed. Triggering it needs write access, so it is written up as a robustness bug in line with rqlite's SECURITY.md. Not retested on v10.10.0 |
| B5 | With `?noparse`, a statement with RETURNING reports the `rows_affected` of the previous statement | Medium-low | rqfuzz | `B5_noparse_returning_rows_affected.md` | Fixed in v10.9.1, which changed how `rows_affected` is computed ([#3127](https://github.com/rqlite/rqlite/issues/3127)) |
| B10 | `random()` in a GROUP BY is rewritten to a literal. SQLite folds "literal IS NOT NULL" to 1, so the query groups by column 1 instead. The result is data that differs from SQLite, or an error on a valid statement | Medium-low | rqfuzz (masked differential) | `B10_groupby_random_rewrite.md` | Fixed for writes by [#3134](https://github.com/rqlite/rqlite/pull/3134) (v10.10.0); still reproduces on strong reads |

## Not filed: known, duplicate or fixed upstream

| ID | Finding | Reason |
|---|---|---|
| B2 | The digit separator in `1_000` is parsed as `1 AS _000`. Writes and strong reads that contain `random()` then return wrong results | Fixed by "Scan digit separators" in [rqlite/sql#118](https://github.com/rqlite/sql/pull/118) (open). Fixed for writes in v10.10.0; still reproduces on strong reads |
| B7 | `LIMIT a, b` is rewritten as `LIMIT a OFFSET b`, which swaps the offset and the row count | Fixed by "Preserve comma-form LIMIT" in rqlite/sql#118. Fixed for writes in v10.10.0; still reproduces on strong reads |
| B3 | A statement that fails to parse skips the `random()` rewrite, so the replicas diverge. Triggers include aggregate ORDER BY, `temp.`-qualified names and digit separators | rqlite/sql#118 covers the syntax: all 2,284 collected statements that failed to parse are accepted by its parser. Fixed for writes in v10.10.0. The underlying behaviour, letting statements through unchanged when they fail to parse, could be raised separately |
| B4 | RETURNING results are silently dropped when parsing fails | Duplicate of [#2394](https://github.com/rqlite/rqlite/issues/2394) (closed); the general fix [#2395](https://github.com/rqlite/rqlite/pull/2395) is still open |
| S1 | After another connection changes the schema, the first `PRAGMA index_list` returns nothing | SQLite's own behaviour: two plain SQLite connections do the same |
| — | DATETIME values are returned as RFC 3339 or `0001-01-01T00:00:00Z` | Known: [#1658](https://github.com/rqlite/rqlite/issues/1658) |
| — | A BLOB in a non-BLOB column comes back as lossy text; -3 in a BOOLEAN column comes back as false | By design: the driver converts values by declared type (#1701, #3047) |
| — | `ORDER BY random()`, `random()` in DEFAULT clauses and triggers, `randomblob(?)`, and `noparse` turning off the rewrite | Documented limitations |

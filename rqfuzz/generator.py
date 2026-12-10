"""rqlite-aware generator of test episodes.

An *episode* is a short, self-contained test: it builds a small schema, loads
some rows, then issues a sequence of HTTP requests (reads, writes, DDL) with a
mix of API options. Every episode is generated from two integer seeds, so it
can be replayed exactly (schema_seed fixes the schema, body_seed the requests).

What makes the generator rqlite-aware (each item is a feature that the
coverage feedback can turn up or down, see DEFAULT_WEIGHTS):

* nondeterminism slots - rqlite must rewrite RANDOM() (and, for strong reads,
  time functions) before replicating a statement. The generator plants calls in
  *masked* form (e.g. typeof(random()), CASE WHEN random() IS NOT NULL ...),
  which forces the parse -> rewrite -> re-print path while keeping the result
  deterministic, so results can still be compared with a reference SQLite.
  The same slot can be rendered *raw* (random()) to test replica consistency.
* modern SQLite syntax that rqlite's own SQL parser must understand: digit
  separators, aggregate ORDER BY, FILTER, window frames, UPSERT, RETURNING,
  ->/->> operators, IS [NOT] DISTINCT FROM, row values, unusual identifiers.
* API surface: multi-statement strings, positional / named parameters,
  ?transaction, ?queue, /db/request, writes to followers, read consistency
  levels, ?noparse, ?associative, ?blob_array, TEMP tables in one request.
* distributed faults (chosen here, executed by the fuzzer): snapshots,
  follower restart / kill, leader kill, follower re-join from empty disk.

Constructs whose divergence the rqlite documentation already explains (RANDOM()
in DEFAULT / triggers / ORDER BY, RANDOMBLOB with a non-literal length) are never
generated in raw form.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field

SLOT = "\x01{}\x01"
SLOT_RE = re.compile("\x01(\\d+)\x01")

# Probability of using a feature at each opportunity. The fuzzer adapts these.
DEFAULT_WEIGHTS: dict[str, float] = {
    # SQL-level
    "nd": 0.35, "digit_sep": 0.06, "hex_lit": 0.05, "weird_ident": 0.15, "comment": 0.06,
    "returning": 0.25, "upsert": 0.25, "window": 0.15, "agg": 0.25, "agg_orderby": 0.25,
    "filter": 0.15, "cte": 0.15, "compound": 0.12, "join": 0.35, "subquery": 0.12,
    "json": 0.12, "rowvalue": 0.06, "distinct_from": 0.06, "datetime_fn": 0.08,
    "strict": 0.15, "without_rowid": 0.1, "generated": 0.12, "check": 0.1, "default": 0.25,
    "fk": 0.12, "index": 0.5, "view": 0.3, "trigger": 0.3, "alter": 0.12, "fts5": 0.04,
    "ctas": 0.06, "pragma": 0.05, "explain": 0.05, "vacuum": 0.02,
    # API-level
    "params": 0.15, "multi_stmt": 0.1, "tx": 0.3, "queue": 0.05, "request_ep": 0.2,
    "follower": 0.2, "strong": 0.3, "linearizable": 0.06, "noparse": 0.03,
    "assoc": 0.04, "blob_array": 0.04, "temp_tx": 0.06,
    # episode-level
    "raw": 0.25, "fault": 0.04, "backup": 0.06,
}

# Features that exist only because the generator knows about rqlite. Setting
# these to zero gives the "plain SQL generator" used in the ablation study.
RQLITE_AWARE = ["nd", "digit_sep", "params", "multi_stmt", "tx", "queue", "request_ep",
                "follower", "strong", "linearizable", "noparse", "assoc", "blob_array",
                "temp_tx", "raw", "fault", "backup"]

FAULTS = ["snapshot", "restart_follower", "kill_follower", "kill_leader", "rejoin_fresh"]

# --- nondeterministic expressions -------------------------------------------
MASK_V = ["typeof(random())", "length(randomblob(4))", "(random() IS NOT NULL)",
          "typeof(randomblob(2))", "length(hex(randomblob(3)))", "sign(abs(random()) + 1)",
          "CASE WHEN random() IS NULL THEN 0 ELSE 1 END", "(abs(random()) >= 0)"]
MASK_V_TIME = ["typeof(date('now'))", "length(datetime('now'))", "(julianday('now') > 2400000)",
               "(unixepoch() > 0)", "(CURRENT_TIMESTAMP IS NOT NULL)", "length(time())",
               "typeof(strftime('%s','now'))", "length(CURRENT_DATE)"]
MASK_B = ["random() IS NOT NULL", "typeof(random()) = 'integer'", "length(randomblob(1)) = 1",
          "abs(random()) >= 0"]
MASK_B_TIME = ["julianday('now') > 0", "date('now') IS NOT NULL", "CURRENT_TIME IS NOT NULL"]
RAW_V = ["random()", "abs(random()) % 1000", "randomblob(4)", "hex(randomblob(4))", "random() % 7",
         "datetime('now')", "julianday('now')", "unixepoch('now', 'subsec')", "CURRENT_TIMESTAMP",
         "strftime('%Y-%m-%d %H:%M:%f', 'now')", "last_insert_rowid()", "changes()"]
RAW_B = ["random() > 0", "random() % 2 = 0", "abs(random()) % 3 > 0"]

SQL_KEYWORDS = set("""abort action add after all alter always analyze and as asc attach autoincrement
before begin between by cascade case cast check collate column commit conflict constraint create cross
current current_date current_time current_timestamp database default deferrable deferred delete desc
detach distinct do drop each else end escape except exclude exclusive exists explain fail filter first
following for foreign from full generated glob group groups having if ignore immediate in index indexed
initially inner insert instead intersect into is isnull join key last left like limit match materialized
natural no not nothing notnull null nulls of offset on or order others outer over partition plan pragma
preceding primary query raise range recursive references regexp reindex release rename replace restrict
returning right rollback row rows savepoint select set table temp temporary then ties to transaction
trigger unbounded union unique update using vacuum values view virtual when where window with without
true false rowid oid _rowid_ strict""".split())
KEYWORD_NAMES = ["select", "order", "group", "values", "key", "index", "from", "where", "limit",
                 "default", "replace", "returning", "window", "filter", "over", "match", "do",
                 "nothing", "action", "temp", "query", "plan", "first", "last", "rows"]
WORDS = ["a", "b", "abc", "rqlite", "raft", "x", "NULL", "0", "12", " 3.0 ", "1e3", "0x10", "it's",
         "ü", "中文", "😀", "a b", "%", "_", "\\", "[x]", '"q"', "", "true", "-1", "1_000"]
TYPES = ["INTEGER", "INT", "TEXT", "REAL", "BLOB", "NUMERIC", "ANY", "", "VARCHAR(20)", "BOOLEAN",
         "DATETIME", "DOUBLE PRECISION", "UNSIGNED BIG INT", "CHARACTER(5)"]
STRICT_TYPES = ["INTEGER", "INT", "TEXT", "REAL", "BLOB", "ANY"]
SAFE_PRAGMA_WRITES = ["foreign_keys", "recursive_triggers", "defer_foreign_keys",
                      "automatic_index", "cell_size_check", "secure_delete", "reverse_unordered_selects"]
PRAGMA_DEFAULTS = {"foreign_keys": "OFF", "recursive_triggers": "OFF", "defer_foreign_keys": "OFF",
                   "automatic_index": "ON", "cell_size_check": "OFF", "secure_delete": "OFF",
                   "reverse_unordered_selects": "OFF", "ignore_check_constraints": "OFF"}


@dataclass
class Slot:
    kind: str
    masked: str
    raw: str


@dataclass
class Stmt:
    sql: str                       # may contain slot markers
    kind: str                      # read | write | ddl | other
    params: list | dict | None = None
    slots: list[Slot] = field(default_factory=list)
    returning: bool = False
    limited: bool = False          # LIMIT without a total order: compare row counts only
    dml: str | None = None         # insert | update | delete
    raw: bool = False              # render slots raw
    order_sensitive: bool = False  # result depends on scan order (e.g. group_concat w/o ORDER BY)

    def render(self, raw: bool | None = None) -> str:
        use_raw = self.raw if raw is None else raw
        return SLOT_RE.sub(lambda m: (self.slots[int(m.group(1))].raw if use_raw
                                      else self.slots[int(m.group(1))].masked), self.sql)

    def payload(self):
        sql = self.render()
        if self.params is None:
            return sql
        if isinstance(self.params, dict):
            return [sql, self.params]
        return [sql, *self.params]


@dataclass
class Request:
    endpoint: str                  # execute | query | request
    stmts: list[Stmt]
    flags: dict = field(default_factory=dict)
    target: str = "leader"         # leader | follower
    multi: bool = False            # all statements sent as one string
    fault_before: str | None = None

    def payload(self) -> list:
        if self.multi:
            return [";\n".join(s.render() for s in self.stmts)]
        return [s.payload() for s in self.stmts]


@dataclass
class Episode:
    schema_seed: int
    body_seed: int
    mode: str                      # masked | raw
    requests: list[Request]
    tags: set[str]
    backup_check: bool = False
    weights: dict | None = None
    force_fault: str | None = None


@dataclass
class Column:
    name: str
    typ: str
    pk: bool = False
    unique: bool = False
    generated: bool = False


@dataclass
class Table:
    name: str
    cols: list[Column]
    kind: str = "table"            # table | view | fts5
    rowid: bool = True
    strict: bool = False


class Gen:
    def __init__(self, weights: dict[str, float] | None = None):
        self.w = dict(DEFAULT_WEIGHTS)
        if weights:
            self.w.update(weights)
        self.r = random.Random(0)
        self.tags: set[str] = set()
        self.tables: list[Table] = []
        self.indexes: list[str] = []
        self.triggers: list[str] = []
        self.n = 0

    # ------------------------------------------------------------ helpers
    def on(self, feat: str, scale: float = 1.0) -> bool:
        if self.r.random() < self.w.get(feat, 0.0) * scale:
            self.tags.add(feat)
            return True
        return False

    def pick(self, seq):
        return self.r.choice(seq)

    def fresh(self, prefix: str) -> str:
        self.n += 1
        return f"{prefix}{self.n}"

    def new_name(self, prefix: str, taken: set[str] | None = None) -> str:
        base = self.fresh(prefix)
        if self.on("weird_ident"):
            k = self.r.randrange(8)
            cand = [self.pick(KEYWORD_NAMES), f"{prefix} {self.n}", f"{prefix}-{self.n}",
                    f"Ü{prefix}{self.n}", f'{prefix}"{self.n}', f"{prefix}.{self.n}",
                    f"{prefix}'{self.n}", f"{prefix}[{self.n}]"][k]
            all_names = {t.name.lower() for t in self.tables} | {i.lower() for i in self.indexes} | \
                {t.lower() for t in self.triggers} | {x.lower() for x in (taken or set())}
            if cand.lower() not in all_names:
                return cand
        return base

    def q(self, name: str) -> str:
        """Render an identifier with a randomly chosen (equivalent) quoting style."""
        plain = re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) and name.lower() not in SQL_KEYWORDS
        opts = ["dq", "bt"] + (["br"] if "]" not in name else [])
        if plain:
            opts += ["plain", "plain", "plain", "case"]
        k = self.pick(opts)
        if k == "plain":
            return name
        if k == "case":
            return name.upper() if self.r.random() < 0.5 else name.capitalize()
        if k == "dq":
            return '"' + name.replace('"', '""') + '"'
        if k == "br":
            return "[" + name + "]"
        return "`" + name.replace("`", "``") + "`"

    def comment(self) -> str:
        return self.pick([" /* c */ ", " /*x*/", "/**/ ", " -- c\n "])

    # ------------------------------------------------------------ literals
    def _digits(self, s: str) -> str:
        if len(s) > 1 and self.on("digit_sep"):
            i = self.r.randrange(1, len(s))
            s = s[:i] + "_" + s[i:]
        return s

    def int_lit(self) -> str:
        r = self.r
        k = r.random()
        if k < 0.05 and self.on("hex_lit"):
            return "0x" + self._digits(format(r.choice([1, 15, 255, 4096, 0x7FFFFFFF, 0xFFFFFFFFFF]), "X"))
        if k < 0.5:
            v = r.randint(-5, 20)
        elif k < 0.8:
            v = r.randint(-100000, 1000000)
        else:
            v = r.choice([0, 1, -1, 2 ** 31, 2 ** 53 + 1, 9223372036854775807, 1000, 1000000])
        s = self._digits(str(abs(v)))
        return f"-{s}" if v < 0 else s

    def real_lit(self) -> str:
        r = self.r
        k = r.randrange(7)
        if k == 0:
            return self._digits(str(r.randint(0, 999))) + "." + self._digits(str(r.randint(0, 999)))
        if k == 1:
            return f"{r.randint(1, 9)}e{r.randint(-5, 20)}"
        if k == 2:
            return "." + str(r.randint(1, 99))
        if k == 3:
            return str(r.randint(1, 99)) + "."
        if k == 4:
            return repr(r.uniform(-1000, 1000))
        if k == 5:
            return r.choice(["0.1", "1.5", "-0.0", "2.0", "1e-300", "1.7976931348623157e308"])
        return self._digits(str(r.randint(100, 99999))) + ".25"

    def str_lit(self) -> str:
        w = self.pick(WORDS)
        if self.r.random() < 0.2:
            w = w + self.pick(WORDS)
        return "'" + w.replace("'", "''") + "'"

    def literal(self) -> str:
        k = self.r.random()
        if k < 0.35:
            return self.int_lit()
        if k < 0.5:
            return self.real_lit()
        if k < 0.75:
            return self.str_lit()
        if k < 0.82:
            return "x'" + "".join(self.pick("0123456789abcdef") for _ in range(2 * self.r.randint(0, 4))) + "'"
        if k < 0.9:
            return "NULL"
        return self.pick(["TRUE", "FALSE", "''", "' '"])

    def param_value(self):
        r = self.r
        return r.choice([r.randint(-10, 10), r.randint(-2 ** 62, 2 ** 62), 2 ** 53 + 1, 0.5, -0.0, 2.0,
                         1e300, "p", "", "ü字", None, True, False, "12", r.random()])

    # ------------------------------------------------------------ statement state
    def begin_stmt(self, read: bool = False, allow_nd: bool = True, params: bool = True):
        self.slots: list[Slot] = []
        self.cur_read = read
        self.nd_budget = (1 + (self.r.random() < 0.3)) if allow_nd and self.on("nd") else 0
        self.pstyle = None
        self.params = None
        if params and self.on("params"):
            self.pstyle = self.pick(["pos", "named"])
            self.params = [] if self.pstyle == "pos" else {}
        self.order_sensitive = False
        self.limited = False

    def end_stmt(self, sql: str, kind: str, **kw) -> Stmt:
        sql = sql.strip()
        if self.on("comment"):
            # Only between the leading keyword and the rest, never inside a literal.
            head, _, tail = sql.partition(" ")
            sql = head + self.comment() + tail
        params = None
        if self.pstyle == "named":
            used = set(re.findall(r":(p\d+)\b", sql))
            params = {k: v for k, v in self.params.items() if k in used} or None
        elif self.pstyle == "pos":
            # Placeholders are numbered (?N) while generating, because expressions
            # are not always generated in textual order. Either keep the numbered
            # form or renumber them into plain '?' in textual order.
            idx = [int(m) for m in re.findall(r"\?(\d+)", sql)]
            if idx and self.r.random() < 0.5:
                vals = []

                def plain(m):
                    vals.append(self.params[int(m.group(1)) - 1])
                    return "?"
                sql = re.sub(r"\?(\d+)", plain, sql)
                params = vals
            elif idx:
                params = self.params[:max(idx)]
        return Stmt(sql=sql, kind=kind, params=params, slots=self.slots,
                    order_sensitive=self.order_sensitive, **kw)

    def slot(self, kind: str) -> str:
        i = len(self.slots)
        if kind == "v":
            masked = self.pick(MASK_V + (MASK_V_TIME if self.cur_read else MASK_V[:2]))
            raw = self.pick(RAW_V)
        else:
            masked = self.pick(MASK_B + (MASK_B_TIME if self.cur_read else []))
            raw = self.pick(RAW_B)
        self.slots.append(Slot(kind, masked, raw))
        return SLOT.format(i)

    def param(self) -> str:
        v = self.param_value()
        if self.pstyle == "pos":
            self.params.append(v)
            return f"?{len(self.params)}"
        name = f"p{len(self.params)}"
        self.params[name] = v
        return ":" + name

    # ------------------------------------------------------------ expressions
    def colref(self, ctx) -> str:
        qual, col = self.pick(ctx)
        if col.name == "*rowid*":
            name = self.pick(["rowid", "_rowid_", "oid"])
        else:
            name = self.q(col.name)
        if qual is not None and (self.r.random() < 0.6 or len({id(q) for q, _ in ctx}) > 1):
            return f"{self.q(qual)}.{name}"
        return name

    def leaf(self, ctx) -> str:
        r = self.r.random()
        if self.nd_budget > 0 and r < 0.25:
            self.nd_budget -= 1
            return self.slot("v")
        if self.pstyle and r < 0.4:
            return self.param()
        if ctx and r < 0.75:
            return self.colref(ctx)
        return self.literal()

    def expr(self, ctx, d: int = 0, agg: bool = False, win: bool = False) -> str:
        r = self.r
        if d >= 3 or r.random() < 0.28 + 0.12 * d:
            return self.leaf(ctx)
        k = r.random()
        e = lambda: self.expr(ctx, d + 1, agg, win)  # noqa: E731
        if agg and k < 0.25:
            return self.aggregate(ctx, d)
        if win and k < 0.35:
            return self.window_fn(ctx, d)
        k = r.random()
        if k < 0.30:
            ops = ["||", "*", "/", "%", "+", "-", "<<", ">>", "&", "|", "<", "<=", ">", ">=", "=",
                   "==", "!=", "<>", "IS", "IS NOT", "AND", "OR", "LIKE", "NOT LIKE", "GLOB", "NOT GLOB"]
            if self.on("distinct_from", 3):
                ops += ["IS DISTINCT FROM", "IS NOT DISTINCT FROM"]
            if self.on("json", 0.5):
                ops += ["->", "->>"]
            op = self.pick(ops)
            s = f"({e()} {op} {e()})"
            if "LIKE" in op and r.random() < 0.15:
                s = s[:-1] + " ESCAPE '\\')"
            return s
        if k < 0.38:
            return f"{self.pick(['-', '+', '~', 'NOT '])}({e()})"
        if k < 0.58:
            return self.func(ctx, d, agg, win)
        if k < 0.63:
            whens = " ".join(f"WHEN {e()} THEN {e()}" for _ in range(r.randint(1, 2)))
            base = e() + " " if r.random() < 0.4 else ""
            els = f" ELSE {e()}" if r.random() < 0.6 else ""
            return f"CASE {base}{whens}{els} END"
        if k < 0.68:
            return f"CAST({e()} AS {self.pick(['INTEGER', 'TEXT', 'REAL', 'BLOB', 'NUMERIC', 'INT', 'VARCHAR(3)'])})"
        if k < 0.72:
            return f"({e()} {self.pick(['', 'NOT '])}BETWEEN {e()} AND {e()})"
        if k < 0.77:
            items = ", ".join(e() for _ in range(r.randint(0, 3)))
            return f"({e()} {self.pick(['', 'NOT '])}IN ({items}))"
        if k < 0.80:
            return f"({e()} {self.pick(['IS NULL', 'IS NOT NULL', 'ISNULL', 'NOTNULL', 'NOT NULL'])})"
        if k < 0.83:
            return f"({e()} COLLATE {self.pick(['NOCASE', 'RTRIM', 'BINARY'])})"
        if k < 0.88 and d < 2 and self.on("subquery"):
            kind = r.randrange(3)
            sub, _ = self.select(d + 2, ncols=1, outer_ctx=ctx)
            if kind == 0:
                return f"({sub})"
            if kind == 1:
                return f"({self.pick(['', 'NOT '])}EXISTS ({sub}))"
            return f"({e()} {self.pick(['', 'NOT '])}IN ({sub}))"
        if k < 0.91 and self.on("rowvalue"):
            return f"(({e()}, {e()}) {self.pick(['=', '<>', '<', '>=', 'IS', 'IS NOT'])} ({e()}, {e()}))"
        if k < 0.93 and self.nd_budget > 0:
            self.nd_budget -= 1
            return f"CASE WHEN {self.slot('b')} THEN {e()} END"
        return self.leaf(ctx)

    SCALAR = [("abs", 1), ("char", 2), ("coalesce", 2), ("concat", 2), ("concat_ws", 3), ("hex", 1),
              ("ifnull", 2), ("iif", 3), ("instr", 2), ("length", 1), ("lower", 1), ("ltrim", 1),
              ("max", 2), ("min", 3), ("nullif", 2), ("octet_length", 1), ("quote", 1), ("replace", 3),
              ("round", 2), ("rtrim", 2), ("sign", 1), ("substr", 3), ("substring", 2), ("trim", 1),
              ("typeof", 1), ("unhex", 1), ("unicode", 1), ("upper", 1), ("likely", 1), ("unlikely", 1)]
    JSONF = [("json", 1), ("json_array", 2), ("json_valid", 1), ("json_type", 1), ("json_quote", 1),
             ("json_array_length", 1)]

    def func(self, ctx, d, agg, win) -> str:
        r = self.r
        e = lambda: self.expr(ctx, d + 1, agg, win)  # noqa: E731
        k = r.random()
        if k < 0.1:
            fmt = self.pick(["'%d'", "'%s|%s'", "'%.2f'", "'%5s'", "'%x'", "'%q'", "'%%%d'", "'%c'", "'%-3d.'"])
            n = fmt.count("%") - 2 * fmt.count("%%")
            return f"{self.pick(['printf', 'format'])}({fmt}{''.join(', ' + e() for _ in range(max(n, 0)))})"
        if k < 0.17 and self.on("datetime_fn"):
            base = self.pick(["'2024-02-29'", "'2000-01-01 12:34:56'", "2460000.5", "'1970-01-01'", e()])
            mod = self.pick(["", ", '+1 month'", ", '-1 day'", ", 'start of month'", ", 'weekday 0'",
                             ", '+1 year', 'start of year'", ", 'unixepoch'", ", 'auto'"])
            fn = self.pick(["date", "time", "datetime", "julianday", "unixepoch"])
            if r.random() < 0.2:
                return f"strftime('%Y/%j %H', {base}{mod})"
            if r.random() < 0.1:
                return f"timediff({base}, '2000-01-01')"
            return f"{fn}({base}{mod})"
        if k < 0.27 and self.on("json"):
            j = r.random()
            if j < 0.3:
                return f"json_extract({self.pick([e(), repr_json(r)])}, {self.pick(["'$'", "'$.a'", "'$[0]'", "'$[#-1]'", "'$.b[1]'"])})"
            if j < 0.5:
                return f"json_object('a', {e()}, 'b', {e()})"
            if j < 0.6:
                return f"json_set({repr_json(r)}, '$.a', {e()})"
            name, n = self.pick(self.JSONF)
            return f"{name}({', '.join(e() for _ in range(n))})"
        if k < 0.3:
            return f"likelihood({e()}, {self.pick(['0.5', '0.0625', '1.0'])})"
        if k < 0.33:
            return f"zeroblob({r.randint(0, 8)})"
        name, n = self.pick(self.SCALAR)
        return f"{name}({', '.join(e() for _ in range(n))})"

    def aggregate(self, ctx, d) -> str:
        r = self.r
        e = lambda: self.expr(ctx, d + 1)  # noqa: E731
        k = r.randrange(10)
        if k == 0:
            s = "count(*)"
        elif k == 1:
            s = f"count(DISTINCT {e()})"
        elif k < 6:
            s = f"{self.pick(['count', 'sum', 'total', 'avg', 'min', 'max'])}({e()})"
        else:
            fn = self.pick(["group_concat", "string_agg", "json_group_array", "group_concat"])
            args = e() if fn == "json_group_array" else f"{e()}, {self.pick([chr(39) + ',' + chr(39), chr(39) + chr(39), chr(39) + ' | ' + chr(39)])}"
            if fn == "group_concat" and r.random() < 0.4:
                args = e()
            if self.on("agg_orderby"):
                args += f" ORDER BY {e()}{self.pick(['', ' DESC', ' ASC'])}"
            else:
                self.order_sensitive = True
            s = f"{fn}({args})"
        if self.on("filter"):
            s += f" FILTER (WHERE {e()})"
        return s

    def sort_expr(self, ctx) -> str:
        """An ORDER BY / GROUP BY term. A bare integer would mean a column index."""
        e = self.expr(ctx, 2)
        if re.fullmatch(r"[-+]?[0-9_]+", e.strip()):
            e = self.colref(ctx) if ctx else f"'{e}'"
        return e

    def window_spec(self, ctx, d) -> str:
        r = self.r
        e = lambda: self.expr(ctx, d + 1)  # noqa: E731
        parts = []
        if r.random() < 0.5:
            parts.append("PARTITION BY " + ", ".join(e() for _ in range(r.randint(1, 2))))
        if r.random() < 0.8:
            parts.append("ORDER BY " + ", ".join(self.sort_expr(ctx) + self.pick(["", " DESC", " NULLS LAST", " ASC NULLS FIRST"])
                                                 for _ in range(r.randint(1, 2))))
        if r.random() < 0.4:
            unit = self.pick(["ROWS", "RANGE", "GROUPS"])
            lo = self.pick(["UNBOUNDED PRECEDING", f"{r.randint(0, 3)} PRECEDING", "CURRENT ROW"])
            hi = self.pick(["CURRENT ROW", f"{r.randint(0, 3)} FOLLOWING", "UNBOUNDED FOLLOWING"])
            ex = self.pick(["", "", " EXCLUDE NO OTHERS", " EXCLUDE CURRENT ROW", " EXCLUDE GROUP", " EXCLUDE TIES"])
            parts.append(f"{unit} BETWEEN {lo} AND {hi}{ex}")
        return " ".join(parts)

    def window_fn(self, ctx, d) -> str:
        r = self.r
        e = lambda: self.expr(ctx, d + 1)  # noqa: E731
        k = r.randrange(6)
        if k == 0:
            f = self.pick(["row_number()", "rank()", "dense_rank()", "percent_rank()", "cume_dist()"])
        elif k == 1:
            f = f"ntile({r.randint(1, 4)})"
        elif k == 2:
            f = f"{self.pick(['lag', 'lead'])}({e()}{self.pick(['', ', 2', ', 1, ' + self.literal()])})"
        elif k == 3:
            f = f"{self.pick(['first_value', 'last_value'])}({e()})"
        elif k == 4:
            f = f"nth_value({e()}, {r.randint(1, 3)})"
        else:
            f = f"{self.pick(['sum', 'count', 'avg', 'min', 'max', 'total', 'group_concat'])}({e()})"
            if self.on("filter"):
                f += f" FILTER (WHERE {e()})"
        if self.cur_window_name and r.random() < 0.4:
            # Window names are left unquoted: SQLite matches OVER names textually.
            return f"{f} OVER {self.cur_window_name}"
        return f"{f} OVER ({self.window_spec(ctx, d)})"

    # ------------------------------------------------------------ SELECT
    def source(self, d: int, ctes: list[Table]):
        """Pick a FROM item. Returns (sql, qualifier, Table)."""
        r = self.r
        cands = [t for t in self.tables if t.kind != "fts5"] + ctes
        k = r.random()
        if d < 2 and (k < 0.08 or not cands):
            n = self.r.randint(1, 3)
            core, _ = self.select_core(d + 2, n, [])
            alias = self.fresh("sq")
            cols = [Column(f"sqc{i}", "") for i in range(n)]
            # A leading empty SELECT gives the subquery's columns known names.
            names = ", ".join(f"NULL AS sqc{i}" for i in range(n))
            return f"(SELECT {names} WHERE 0 UNION ALL {core}) AS {self.q(alias)}", alias, Table(alias, cols, kind="sub")
        if k < 0.12 and self.on("json"):
            alias = self.fresh("j")
            cols = [Column(c, "") for c in ["key", "value", "type", "atom", "id", "parent", "fullkey", "path"]]
            return f"{self.pick(['json_each', 'json_tree'])}({repr_json(r)}) AS {self.q(alias)}", alias, Table(alias, cols, kind="sub")
        if not cands:
            return None
        t = self.pick(cands)
        if r.random() < 0.3:
            alias = self.fresh("a")
            hint = ""
            return f"{self.q(t.name)} AS {self.q(alias)}{hint}", alias, t
        hint = " NOT INDEXED" if t.kind == "table" and r.random() < 0.05 else ""
        return f"{self.q(t.name)}{hint}", t.name, t

    def ctx_of(self, qual: str, t: Table):
        ctx = [(qual, c) for c in t.cols]
        if t.kind == "table" and t.rowid:
            ctx.append((qual, Column("*rowid*", "INTEGER")))
        return ctx

    def select_core(self, d: int, ncols: int | None, ctes: list[Table], outer_ctx=None):
        r = self.r
        ctx = []
        from_sql = ""
        if r.random() < 0.9:
            src = self.source(d, ctes)
            if src:
                sql, qual, t = src
                ctx = self.ctx_of(qual, t)
                from_sql = " FROM " + sql
                njoin = r.randint(1, 2) if self.on("join") else 0
                for _ in range(njoin):
                    src2 = self.source(d + 1, ctes)
                    if not src2:
                        break
                    sql2, qual2, t2 = src2
                    if qual2.lower() in {(q or "").lower() for q, _ in ctx}:
                        continue
                    jt = self.pick([",", " JOIN", " INNER JOIN", " LEFT JOIN", " LEFT OUTER JOIN", " RIGHT JOIN",
                                    " FULL OUTER JOIN", " CROSS JOIN", " NATURAL JOIN"])
                    ctx2 = ctx + self.ctx_of(qual2, t2)
                    on = ""
                    if jt not in (",", " CROSS JOIN", " NATURAL JOIN"):
                        common = {c.name.lower() for c in t.cols} & {c.name.lower() for c in t2.cols}
                        if common and r.random() < 0.3:
                            on = f" USING ({self.q(self.pick(sorted(common)))})"
                        else:
                            on = f" ON {self.expr(ctx2, 1)}"
                    from_sql += f"{jt} {sql2}{on}"
                    ctx = ctx2
        full_ctx = ctx + (outer_ctx or [])
        aggq = self.on("agg") and d < 3
        winq = (not aggq) and ctx and self.on("window")
        prev_window = self.cur_window_name
        wname = self.fresh("w") if winq and r.random() < 0.4 else None
        self.cur_window_name = wname
        group_exprs = []
        n = ncols or r.randint(1, 4)
        cols = []
        star = ncols is None and ctx and r.random() < 0.15 and not aggq
        if star:
            cols.append("*")
            n = None
        else:
            if aggq and ctx and r.random() < 0.6:
                group_exprs = [self.sort_expr(full_ctx) for _ in range(r.randint(1, 2))]
            for i in range(n):
                if aggq and group_exprs and r.random() < 0.4:
                    e_ = self.pick(group_exprs)
                elif aggq:
                    e_ = self.aggregate(full_ctx, 1)
                else:
                    e_ = self.expr(full_ctx, 0, win=bool(winq))
                alias = f" AS {self.q(self.fresh('c'))}" if r.random() < 0.3 else ""
                cols.append(e_ + alias)
        distinct = self.pick(["", "", "", "DISTINCT ", "ALL "])
        sql = f"SELECT {distinct}{', '.join(cols)}{from_sql}"
        if ctx and r.random() < 0.6:
            sql += f" WHERE {self.expr(full_ctx)}"
            if self.nd_budget > 0 and r.random() < 0.5:
                self.nd_budget -= 1
                sql += f" AND {self.slot('b')}"
        if aggq and not star:
            if group_exprs:
                sql += " GROUP BY " + ", ".join(group_exprs)
            if r.random() < 0.3:
                sql += f" HAVING {self.aggregate(full_ctx, 1)} {self.pick(['>', '<=', 'IS NOT', '='])} {self.literal()}"
        if wname:
            sql += f" WINDOW {wname} AS ({self.window_spec(full_ctx, 1)})"
        self.cur_window_name = prev_window
        self.last_ctx = full_ctx
        return sql, n

    def select(self, d: int = 0, ncols: int | None = None, outer_ctx=None):
        """Returns (sql, number of result columns or None for '*')."""
        r = self.r
        ctes: list[Table] = []
        with_sql = ""
        if d < 2 and self.on("cte"):
            items = []
            for _ in range(r.randint(1, 2)):
                name = self.fresh("cte")
                if r.random() < 0.3:
                    items.append(f"{self.q(name)}(x) AS (VALUES({self.int_lit()}) UNION ALL "
                                 f"SELECT x + 1 FROM {self.q(name)} WHERE x < {r.randint(1, 6)})")
                    ctes.append(Table(name, [Column("x", "")], kind="cte"))
                    recursive = True
                else:
                    k = r.randint(1, 3)
                    body, _ = self.select_core(d + 2, k, ctes)
                    cn = [f"x{i}" for i in range(k)]
                    mat = self.pick(["", "", "MATERIALIZED ", "NOT MATERIALIZED "])
                    items.append(f"{self.q(name)}({', '.join(cn)}) AS {mat}({body})")
                    ctes.append(Table(name, [Column(c, "") for c in cn], kind="cte"))
            rec = "RECURSIVE " if any("UNION ALL SELECT x + 1" in i for i in items) or r.random() < 0.2 else ""
            with_sql = f"WITH {rec}{', '.join(items)} "
        if r.random() < 0.05 and ncols:
            rows = ", ".join("(" + ", ".join(self.expr([], 2) for _ in range(ncols)) + ")"
                             for _ in range(r.randint(1, 3)))
            return with_sql + "VALUES " + rows, ncols
        sql, n = self.select_core(d, ncols, ctes, outer_ctx)
        if n is not None and d < 2 and self.on("compound"):
            sql2, _ = self.select_core(d + 1, n, ctes, outer_ctx)
            sql = f"{sql} {self.pick(['UNION', 'UNION ALL', 'INTERSECT', 'EXCEPT'])} {sql2}"
            order_items = [str(i + 1) for i in range(n)]
        else:
            order_items = None
        if r.random() < 0.35:
            if order_items:
                ob = ", ".join(self.pick(order_items) + self.pick(["", " DESC", " NULLS FIRST"]) for _ in range(1))
            else:
                octx = self.last_ctx or []
                ob = ", ".join(self.sort_expr(octx) + self.pick(["", " DESC", " ASC NULLS LAST", " COLLATE NOCASE"])
                               for _ in range(r.randint(1, 2)))
            sql += f" ORDER BY {ob}"
        if r.random() < 0.15:
            sql += self.pick([f" LIMIT {r.randint(0, 5)}", f" LIMIT {r.randint(1, 5)} OFFSET {r.randint(0, 3)}",
                              f" LIMIT {r.randint(0, 2)}, {r.randint(1, 4)}"])
            self.limited = True
        return with_sql + sql, n

    # ------------------------------------------------------------ DDL
    def create_table(self) -> Stmt:
        r = self.r
        self.begin_stmt(allow_nd=False, params=False)
        name = self.new_name("t")
        strict = self.on("strict")
        wr = self.on("without_rowid")
        cols: list[Column] = []
        defs = []
        pk = False
        for i in range(r.randint(1, 5)):
            cname = self.new_name("c", {c.name for c in cols})
            if cname.lower() in {c.name.lower() for c in cols}:
                cname = self.fresh("c")
            typ = self.pick(STRICT_TYPES if strict else TYPES)
            col = Column(cname, typ)
            parts = [self.q(cname)] + ([typ] if typ else [])
            gen = i > 0 and self.on("generated")
            if not gen and not pk and (wr and i == 0 or r.random() < 0.25):
                auto = " AUTOINCREMENT" if typ == "INTEGER" and not wr and r.random() < 0.3 else ""
                parts.append("PRIMARY KEY" + (self.pick(["", " DESC", " ASC"]) if not auto else "") + auto)
                pk = col.pk = True
            if r.random() < 0.12:
                parts.append("NOT NULL" + self.pick(["", "", " ON CONFLICT IGNORE", " ON CONFLICT REPLACE"]))
            if not gen and not col.pk and r.random() < 0.15:
                parts.append("UNIQUE")
                col.unique = True
            if not gen and self.on("default"):
                parts.append("DEFAULT " + self.pick([self.literal(), f"({self.expr([], 2)})", self.int_lit()]))
            if self.on("check"):
                parts.append(f"CHECK ({self.expr([(None, c) for c in cols + [col]], 1)})")
            if r.random() < 0.08:
                parts.append("COLLATE " + self.pick(["NOCASE", "RTRIM", "BINARY"]))
            if self.on("fk", 0.5) and self.tables:
                parent = self.pick([t for t in self.tables if t.kind == "table"] or [None])
                if parent:
                    pc = self.pick(parent.cols)
                    parts.append(f"REFERENCES {self.q(parent.name)}({self.q(pc.name)})"
                                 + self.pick(["", " ON DELETE CASCADE", " ON DELETE SET NULL", " ON UPDATE CASCADE"]))
            if gen:
                parts.append(f"{self.pick(['GENERATED ALWAYS AS', 'AS'])} ({self.expr([(None, c) for c in cols], 1)})"
                             + self.pick(["", " STORED", " VIRTUAL"]))
                col.generated = True
            cols.append(col)
            defs.append(" ".join(parts))
        if wr and not pk:
            defs.append(f"PRIMARY KEY ({self.q(cols[0].name)})")
            cols[0].pk = True
        if len(cols) > 1 and r.random() < 0.15:
            a, b = r.sample(cols, 2)
            defs.append(f"UNIQUE ({self.q(a.name)}, {self.q(b.name)})")
            a.unique = True
        opts = []
        if wr:
            opts.append("WITHOUT ROWID")
        if strict:
            opts.append("STRICT")
        ine = "IF NOT EXISTS " if r.random() < 0.2 else ""
        sql = f"CREATE TABLE {ine}{self.q(name)} ({', '.join(defs)}){' ' + ', '.join(opts) if opts else ''}"
        self.tables.append(Table(name, cols, rowid=not wr, strict=strict))
        return self.end_stmt(sql, "ddl")

    def create_fts(self) -> Stmt:
        self.begin_stmt(allow_nd=False, params=False)
        name = self.fresh("fts")
        cols = [Column(f"f{i}", "") for i in range(self.r.randint(1, 3))]
        self.tables.append(Table(name, cols, kind="fts5", rowid=True))
        return self.end_stmt(f"CREATE VIRTUAL TABLE {self.q(name)} USING fts5({', '.join(c.name for c in cols)})", "ddl")

    def create_index(self) -> Stmt | None:
        tabs = [t for t in self.tables if t.kind == "table"]
        if not tabs:
            return None
        self.begin_stmt(allow_nd=False, params=False)
        t = self.pick(tabs)
        name = self.new_name("i")
        ctx = [(None, c) for c in t.cols]
        items = []
        for _ in range(self.r.randint(1, 2)):
            if self.r.random() < 0.7:
                items.append(self.q(self.pick(t.cols).name) + self.pick(["", " DESC", " COLLATE NOCASE"]))
            else:
                items.append(f"({self.expr(ctx, 2)})")
        where = f" WHERE {self.expr(ctx, 1)}" if self.r.random() < 0.2 else ""
        uniq = "UNIQUE " if self.r.random() < 0.15 else ""
        self.indexes.append(name)
        return self.end_stmt(f"CREATE {uniq}INDEX {self.pick(['', 'IF NOT EXISTS '])}{self.q(name)} ON "
                             f"{self.q(t.name)} ({', '.join(items)}){where}", "ddl")

    def create_view(self) -> Stmt:
        self.begin_stmt(read=False, allow_nd=True, params=False)
        name = self.new_name("v")
        n = self.r.randint(1, 3)
        body, _ = self.select(1, ncols=n)
        cn = [f"vc{i}" for i in range(n)]
        self.tables.append(Table(name, [Column(c, "") for c in cn], kind="view"))
        return self.end_stmt(f"CREATE VIEW {self.q(name)}({', '.join(cn)}) AS {body}", "ddl")

    def create_trigger(self) -> Stmt | None:
        tabs = [t for t in self.tables if t.kind == "table"]
        if not tabs:
            return None
        r = self.r
        self.begin_stmt(allow_nd=True, params=False)
        t = self.pick(tabs)
        name = self.new_name("tr")
        ev = self.pick(["INSERT", "DELETE", "UPDATE", "UPDATE OF"])
        when = self.pick(["BEFORE", "AFTER", "AFTER", ""])
        evs = f"UPDATE OF {self.q(self.pick(t.cols).name)}" if ev == "UPDATE OF" else ev
        rows = []
        if ev != "DELETE":
            rows += [("NEW", c) for c in t.cols]
        if ev != "INSERT":
            rows += [("OLD", c) for c in t.cols]
        body = []
        for _ in range(r.randint(1, 2)):
            target = self.pick(tabs)
            k = r.random()
            if k < 0.45:
                wcols = [c for c in target.cols if not c.generated]
                if not wcols:
                    continue
                vals = ", ".join(self.expr(rows, 1) for _ in wcols)
                body.append(f"INSERT OR IGNORE INTO {self.q(target.name)}({', '.join(self.q(c.name) for c in wcols)}) "
                            f"VALUES ({vals})")
            elif k < 0.7:
                c = self.pick([c for c in target.cols if not c.generated] or target.cols)
                body.append(f"UPDATE OR IGNORE {self.q(target.name)} SET {self.q(c.name)} = {self.expr(rows, 1)} "
                            f"WHERE {self.expr(rows + [(None, x) for x in target.cols], 1)}")
            elif k < 0.85:
                body.append(f"DELETE FROM {self.q(target.name)} WHERE {self.expr(rows + [(None, x) for x in target.cols], 1)}")
            else:
                body.append(f"SELECT RAISE({self.pick(['IGNORE', 'ABORT, ' + chr(39) + 'nope' + chr(39)])}) "
                            f"WHERE {self.expr(rows, 1)}")
        if not body:
            return None
        cond = f" WHEN {self.expr(rows, 1)}" if r.random() < 0.3 else ""
        self.triggers.append(name)
        return self.end_stmt(f"CREATE TRIGGER {self.q(name)} {when} {evs} ON {self.q(t.name)}"
                             f"{' FOR EACH ROW' if r.random() < 0.5 else ''}{cond} BEGIN {'; '.join(body)}; END", "ddl")

    def alter(self) -> Stmt | None:
        tabs = [t for t in self.tables if t.kind == "table"]
        if not tabs:
            return None
        self.begin_stmt(allow_nd=False, params=False)
        t = self.pick(tabs)
        k = self.r.randrange(4)
        if k == 0:
            new = self.new_name("t")
            sql = f"ALTER TABLE {self.q(t.name)} RENAME TO {self.q(new)}"
            t.name = new
        elif k == 1:
            c = self.pick(t.cols)
            new = self.new_name("c", {x.name for x in t.cols})
            sql = f"ALTER TABLE {self.q(t.name)} RENAME COLUMN {self.q(c.name)} TO {self.q(new)}"
            c.name = new
        elif k == 2:
            c = Column(self.new_name("c", {x.name for x in t.cols}), self.pick(STRICT_TYPES if t.strict else TYPES))
            dflt = f" DEFAULT {self.literal()}" if self.r.random() < 0.5 else ""
            sql = f"ALTER TABLE {self.q(t.name)} ADD COLUMN {self.q(c.name)} {c.typ}{dflt}"
            t.cols.append(c)
        else:
            if len(t.cols) < 2:
                return None
            c = self.pick(t.cols)
            sql = f"ALTER TABLE {self.q(t.name)} DROP COLUMN {self.q(c.name)}"
            t.cols.remove(c)
        return self.end_stmt(sql, "ddl")

    # ------------------------------------------------------------ DML
    def returning(self, t: Table, qual: str | None) -> str:
        if not self.on("returning"):
            return ""
        if self.r.random() < 0.3:
            return " RETURNING *"
        ctx = [(qual, c) for c in t.cols]
        items = [self.expr(ctx, 1) + (f" AS {self.q(self.fresh('r'))}" if self.r.random() < 0.3 else "")
                 for _ in range(self.r.randint(1, 3))]
        return " RETURNING " + ", ".join(items)

    def writable(self, t: Table) -> list[Column]:
        return [c for c in t.cols if not c.generated]

    def insert(self, t: Table, simple: bool = False) -> Stmt:
        r = self.r
        self.begin_stmt(allow_nd=not simple, params=not simple)
        self.limited = False
        verb = self.pick(["INSERT", "INSERT", "INSERT OR REPLACE", "INSERT OR IGNORE", "REPLACE",
                          "INSERT OR ABORT", "INSERT OR FAIL", "INSERT OR ROLLBACK"]) if not simple else \
            self.pick(["INSERT OR IGNORE", "INSERT"])
        wcols = self.writable(t)
        if t.kind == "fts5":
            wcols = t.cols
        alias = self.fresh("x") if not simple and r.random() < 0.1 else None
        explicit = r.random() < 0.7 or t.kind == "fts5"
        cols = r.sample(wcols, r.randint(1, len(wcols))) if explicit and wcols else wcols
        head = f"{verb} INTO {self.q(t.name)}{' AS ' + self.q(alias) if alias else ''}"
        if explicit:
            head += f" ({', '.join(self.q(c.name) for c in cols)})"
        k = r.random()
        src_select = False
        if simple or k < 0.65:
            rows = ", ".join("(" + ", ".join(self.expr([], 1 if not simple else 3) for _ in cols) + ")"
                             for _ in range(r.randint(1, 4)))
            body = f" VALUES {rows}"
        elif k < 0.92:
            sel, _ = self.select(1, ncols=len(cols))
            body = f" {sel}"
            src_select = True
        else:
            body = " DEFAULT VALUES"
            head = f"{verb} INTO {self.q(t.name)}"
        up = ""
        if not simple and t.kind == "table" and body != " DEFAULT VALUES" and verb.startswith("INSERT") \
                and self.on("upsert"):
            if src_select:
                body = f" SELECT * FROM ({body.strip()}) WHERE true"
            qual = alias or t.name
            ctx = [(qual, c) for c in t.cols] + [("excluded", c) for c in t.cols]
            keys = [c for c in t.cols if c.pk or c.unique]
            for _ in range(r.randint(1, 2)):
                target = f"({self.q(self.pick(keys).name)})" if keys and r.random() < 0.8 else ""
                if r.random() < 0.35 or not wcols:
                    up += f" ON CONFLICT{target} DO NOTHING"
                else:
                    sets = ", ".join(f"{self.q(c.name)} = " + ("excluded." + self.q(c.name) if r.random() < 0.5
                                                                else self.expr(ctx, 1))
                                     for c in r.sample(wcols, r.randint(1, len(wcols))))
                    where = f" WHERE {self.expr(ctx, 1)}" if r.random() < 0.3 else ""
                    up += f" ON CONFLICT{target} DO UPDATE SET {sets}{where}"
                if not target:
                    break
        ret = "" if simple or t.kind == "fts5" else self.returning(t, alias or t.name)
        return self.end_stmt(head + body + up + ret, "write", dml="insert", returning=bool(ret),
                             limited=self.limited)

    def update(self, t: Table) -> Stmt | None:
        r = self.r
        wcols = self.writable(t)
        if not wcols:
            return None
        self.begin_stmt()
        self.limited = False
        alias = self.fresh("u") if r.random() < 0.15 else None
        qual = alias or t.name
        ctx = [(qual, c) for c in t.cols]
        fr = ""
        if r.random() < 0.1 and len(self.tables) > 1:
            other = self.pick([x for x in self.tables if x is not t and x.kind != "fts5"] or [t])
            if other is not t:
                fr = f" FROM {self.q(other.name)}"
                ctx = ctx + [(other.name, c) for c in other.cols]
        sets = []
        cols = r.sample(wcols, r.randint(1, len(wcols)))
        if len(cols) >= 2 and self.on("rowvalue"):
            sets.append(f"({', '.join(self.q(c.name) for c in cols)}) = ({', '.join(self.expr(ctx, 1) for _ in cols)})")
        else:
            sets = [f"{self.q(c.name)} = {self.expr(ctx, 1)}" for c in cols]
        verb = self.pick(["UPDATE", "UPDATE", "UPDATE OR IGNORE", "UPDATE OR REPLACE", "UPDATE OR FAIL", "UPDATE OR ROLLBACK"])
        sql = f"{verb} {self.q(t.name)}{' AS ' + self.q(alias) if alias else ''} SET {', '.join(sets)}{fr}"
        if r.random() < 0.7:
            sql += f" WHERE {self.expr(ctx)}"
        ret = self.returning(t, qual)
        return self.end_stmt(sql + ret, "write", dml="update", returning=bool(ret), limited=self.limited)

    def delete(self, t: Table) -> Stmt:
        r = self.r
        self.begin_stmt()
        self.limited = False
        ctx = [(t.name, c) for c in t.cols]
        sql = f"DELETE FROM {self.q(t.name)}"
        if r.random() < 0.8:
            sql += f" WHERE {self.expr(ctx)}"
        ret = "" if t.kind == "fts5" else self.returning(t, t.name)
        return self.end_stmt(sql + ret, "write", dml="delete", returning=bool(ret), limited=self.limited)

    def read(self) -> Stmt:
        r = self.r
        self.begin_stmt(read=True)
        self.limited = False
        k = r.random()
        if k < 0.04 and self.tables:
            t = self.pick(self.tables)
            fn = self.pick(["table_info", "table_xinfo", "index_list", "foreign_key_list"])
            sql = self.pick([f"PRAGMA {fn}({self.q(t.name)})", f"SELECT * FROM pragma_{fn}('{t.name.replace(chr(39), chr(39) * 2)}')"])
            return self.end_stmt(sql, "read")
        if k < 0.08:
            fts = [t for t in self.tables if t.kind == "fts5"]
            if fts:
                t = self.pick(fts)
                sql = f"SELECT rowid, * FROM {self.q(t.name)} WHERE {self.q(t.name)} MATCH '{self.pick(['a', 'abc', 'rqlite OR raft', 'x*'])}'"
                return self.end_stmt(sql, "read", limited=True)
        sql, _ = self.select(0)
        if self.on("explain"):
            sql = self.pick(["EXPLAIN ", "EXPLAIN QUERY PLAN "]) + sql
            return self.end_stmt(sql, "other", limited=True)
        return self.end_stmt(sql, "read", limited=self.limited)

    def misc(self, raw: bool) -> Stmt | None:
        r = self.r
        self.begin_stmt(allow_nd=False, params=False)
        k = r.random()
        if k < 0.4 and self.on("pragma", 6):
            p = self.pick(SAFE_PRAGMA_WRITES + (["ignore_check_constraints"] if raw else []))
            return self.end_stmt(f"PRAGMA {p} = {self.pick(['ON', 'OFF', '1', '0'])}", "other")
        if k < 0.55:
            tabs = [t for t in self.tables if t.kind == "table"]
            arg = self.q(self.pick(tabs).name) if tabs and r.random() < 0.5 else self.pick(["", "NOCASE", "BINARY"])
            return self.end_stmt(f"REINDEX {arg}".strip(), "other")
        if k < 0.65 and raw:
            return self.end_stmt(self.pick(["ANALYZE", "PRAGMA optimize"]), "other")
        if k < 0.7 and self.on("vacuum", 10):
            return self.end_stmt("VACUUM", "other")
        if k < 0.85:
            tabs = [t for t in self.tables if t.kind == "table"]
            if tabs and self.on("ctas", 5):
                name = self.new_name("t")
                sel, n = self.select(1)
                # The new table's column names are hard to predict, so it is not
                # registered for later statements.
                return self.end_stmt(f"CREATE TABLE {self.q(name)} AS {sel}", "ddl")
        drop = self.pick(["INDEX", "TRIGGER", "VIEW"])
        pool = {"INDEX": self.indexes, "TRIGGER": self.triggers,
                "VIEW": [t.name for t in self.tables if t.kind == "view"]}[drop]
        if pool:
            name = self.pick(pool)
            if drop == "VIEW":
                self.tables = [t for t in self.tables if t.name != name]
            else:
                pool.remove(name)
            return self.end_stmt(f"DROP {drop} IF EXISTS {self.q(name)}", "ddl")
        return None

    def temp_request(self) -> Request | None:
        """The documented TEMP-table pattern: create, use and drop in one transaction."""
        tabs = [t for t in self.tables if t.kind == "table" and self.writable(t)]
        if not tabs:
            return None
        t = self.pick(tabs)
        wcols = self.writable(t)
        tmp = self.fresh("tmp")
        self.begin_stmt(allow_nd=False, params=False)
        create = self.end_stmt(f"CREATE TEMP TABLE {self.q(tmp)} AS SELECT "
                               + ", ".join(f"{self.literal()} AS {self.q('k' + str(i))}" for i in range(len(wcols))), "ddl")
        self.begin_stmt(allow_nd=True, params=False)
        ref = self.pick([f"temp.{self.q(tmp)}", self.q(tmp)])
        vals = []
        for i in range(len(wcols)):
            if self.nd_budget > 0 and self.r.random() < 0.5:
                self.nd_budget -= 1
                vals.append(self.slot("v"))
            else:
                vals.append(self.q("k" + str(i)))
        ins = self.end_stmt(f"INSERT INTO {self.q(t.name)} ({', '.join(self.q(c.name) for c in wcols)}) "
                            f"SELECT {', '.join(vals)} FROM {ref}", "write", dml="insert")
        self.begin_stmt(allow_nd=False, params=False)
        drop = self.end_stmt(f"DROP TABLE {self.q(tmp)}", "ddl")
        self.tags.add("temp_tx")
        return Request("execute", [create, ins, drop], {"transaction": True})

    # ------------------------------------------------------------ requests / episodes
    def dml(self) -> Stmt | None:
        tabs = [t for t in self.tables if t.kind in ("table", "fts5")]
        if not tabs:
            return None
        t = self.pick(tabs)
        k = self.r.random()
        if k < 0.5:
            return self.insert(t)
        if k < 0.8:
            return self.update(t)
        return self.delete(t)

    def write_request(self, raw: bool) -> Request | None:
        r = self.r
        stmts = [s for s in (self.dml() for _ in range(r.choice([1, 1, 1, 2, 3]))) if s]
        if not stmts:
            return None
        flags = {}
        endpoint = "request" if self.on("request_ep") else "execute"
        if len(stmts) > 1 and self.on("tx"):
            flags["transaction"] = True
        if not any(s.returning for s in stmts) and endpoint == "execute" and self.on("queue"):
            flags["queue"] = True
            flags["wait"] = True
        if self.on("noparse"):
            flags["noparse"] = True
        multi = len(stmts) > 1 and not any(s.params for s in stmts) and self.on("multi_stmt")
        target = "follower" if self.on("follower") else "leader"
        return Request(endpoint, stmts, flags, target, multi)

    def read_request(self) -> Request:
        r = self.r
        stmts = [self.read() for _ in range(r.choice([1, 1, 2, 3]))]
        flags = {}
        if self.on("strong"):
            flags["level"] = "strong"
        elif self.on("linearizable"):
            flags["level"] = "linearizable"
        else:
            flags["level"] = self.pick(["weak", "weak", "none", "auto"])
        if self.on("assoc"):
            flags["associative"] = True
        if self.on("blob_array"):
            flags["blob_array"] = True
        endpoint = "request" if self.on("request_ep") else "query"
        target = "follower" if flags["level"] not in ("none", "auto") and self.on("follower") else "leader"
        return Request(endpoint, stmts, flags, target)

    def episode(self, schema_seed: int, body_seed: int, mode: str | None = None,
                force_fault: str | None = None) -> Episode:
        self.tags = set()
        self.tables, self.indexes, self.triggers, self.n = [], [], [], 0
        self.cur_window_name = None
        self.last_ctx = []
        self.limited = False
        # ---- schema and initial data (depends only on schema_seed)
        self.r = random.Random(schema_seed)
        setup: list[Request] = []
        for _ in range(self.r.randint(1, 3)):
            setup.append(Request("execute", [self.create_table()]))
        if self.on("fts5"):
            setup.append(Request("execute", [self.create_fts()]))
        for t in list(self.tables):
            n = self.r.randint(1, 3)
            setup.append(Request("execute", [self.insert(t, simple=True) for _ in range(n)]))
        # ---- body (depends on body_seed)
        self.r = random.Random(body_seed)
        # Always consume the same random draws, whatever the caller forces, so an
        # episode can be regenerated exactly from (seeds, weights, mode, fault).
        raw_draw = self.on("raw")
        if mode is None:
            mode = "raw" if raw_draw else "masked"
        if mode == "masked":
            self.tags.discard("raw")
        raw = mode == "raw"
        if self.on("index"):
            s = self.create_index()
            if s:
                setup.append(Request("execute", [s]))
        if self.on("view"):
            setup.append(Request("execute", [self.create_view()]))
        if self.on("trigger"):
            s = self.create_trigger()
            if s:
                setup.append(Request("execute", [s]))
        body: list[Request] = []
        for _ in range(self.r.randint(3, 10)):
            k = self.r.random()
            req = None
            if k < 0.45:
                req = self.write_request(raw)
            elif k < 0.8:
                req = self.read_request()
            elif k < 0.88:
                s = self.pick([self.create_index, self.create_view, self.create_trigger] +
                              ([self.alter] if self.on("alter", 4) else []))()
                req = Request("execute", [s]) if s else None
            elif k < 0.93 and self.on("temp_tx", 6):
                req = self.temp_request()
            else:
                s = self.misc(raw)
                req = Request("execute", [s]) if s else None
            if req:
                body.append(req)
        if raw:
            for req in body:
                for s in req.stmts:
                    s.raw = True
        fault_draw = self.on("fault")
        if body:
            idx, kind = self.r.randrange(len(body)), self.pick(FAULTS)
            if force_fault or fault_draw:
                body[idx].fault_before = force_fault or kind
        for req in body:
            if req.fault_before:
                self.tags.add("fault:" + req.fault_before)
        ep = Episode(schema_seed, body_seed, mode, setup + body, set(self.tags), weights=dict(self.w),
                     force_fault=force_fault)
        ep.backup_check = (not raw) and self.on("backup")
        if ep.backup_check:
            ep.tags.add("backup")
        ep.tags.add("mode:" + mode)
        return ep


def repr_json(r: random.Random) -> str:
    return r.choice(["'{\"a\":1,\"b\":[1,2,{\"c\":null}]}'", "'[1,2,3]'", "'{}'", "'[]'",
                     "'\"s\"'", "'{\"a\":\"x\"}'", "'[{\"a\":1},{\"a\":2}]'", "'{\"a\":1.5e300}'"])

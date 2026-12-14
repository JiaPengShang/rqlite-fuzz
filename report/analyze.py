"""Aggregate the comparison experiment (runs/exp/<config>-r<k>) into the tables
and figures used in chapter 5 of the report.

usage: python report/analyze.py [runs/exp]
writes report/results.md, report/figures/fig2_coverage_time.png,
       report/figures/fig3_coverage_pkg.png
"""

import json
import statistics as st
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FixedLocator, FuncFormatter  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from rqfuzz.triage import classify_run  # noqa: E402

EXP = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "runs/exp2"
FIG = HERE / "figures"
FULL_RUN_S = 1700  # a round counts only if it ran (almost) the full 30 minutes

# fixed categorical order (reference palette slots 1-4) + line style / marker so
# the figures survive grayscale printing
CONFIGS = [
    ("rqfuzz", "rqfuzz（完整）", "#257de0", "-", "o"),
    ("noguide", "rqfuzz−guidance", "#f47230", "--", "s"),
    ("plain", "rqfuzz−aware", "#00b894", "-.", "^"),
    ("sqlancer", "SQLancer（基线）", "#f2a600", ":", "D"),
]
TEXT, TEXT2, GRID = "#191919", "#666666", "#e5e5e5"
BUGS = ["B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8", "B9", "B10", "B11"]

GROUPS = [  # (label, package prefixes relative to github.com/rqlite/rqlite/v10/)
    ("SQL 解析器（rqlite/sql）", ["@github.com/rqlite/sql"]),
    ("SQL 改写（command/sql）", ["command/sql"]),
    ("命令编码（command/*）", ["command", "command/encoding", "command/proto", "command/chunking"]),
    ("数据库层（db/*）", ["db", "db/"]),
    ("存储与 Raft（store/*）", ["store", "store/"]),
    ("快照（snapshot/*）", ["snapshot", "snapshot/"]),
    ("HTTP API（http/*）", ["http", "http/"]),
    ("集群通信（cluster/tcp/proxy/queue）", ["cluster", "cluster/", "tcp", "tcp/", "proxy", "queue"]),
]

plt.rcParams.update({
    "font.sans-serif": ["STHeiti", "Hiragino Sans GB", "Arial Unicode MS", "DejaVu Sans"],
    "axes.unicode_minus": False, "font.size": 9, "axes.edgecolor": TEXT2, "axes.labelcolor": TEXT,
    "xtick.color": TEXT2, "ytick.color": TEXT2, "text.color": TEXT,
})


def load():
    runs = {}
    for key, *_ in CONFIGS:
        for d in sorted(EXP.glob(f"{key}-r*")):
            sp = d / "summary.json"
            if not sp.exists():
                continue
            s = json.loads(sp.read_text())
            if s.get("elapsed_s", 0) < FULL_RUN_S:
                continue
            s["_findings"] = [json.loads(l) for l in (d / "findings.jsonl").open()] if (d / "findings.jsonl").exists() else []
            runs.setdefault(key, []).append((d.name, s))
    return runs


def pkg_in(pkg, prefixes):
    rel = pkg.replace("github.com/rqlite/rqlite/v10/", "")
    for p in prefixes:
        if p.startswith("@"):
            if pkg == p[1:]:
                return True
        elif p.endswith("/"):
            if rel.startswith(p) and not pkg.startswith("github.com/rqlite/sql"):
                return True
        elif rel == p:
            return True
    return False


def step_at(hist, t):
    v = hist[0][2]
    for ht, _, pct in hist:
        if ht > t:
            break
        v = pct
    return v


def time_to(hist, pct):
    for ht, _, p in hist:
        if p >= pct:
            return ht
    return None


def ms(xs, fmt="{:.2f}"):
    if not xs:
        return "—"
    if len(xs) == 1:
        return fmt.format(xs[0])
    return (fmt + " ± " + fmt).format(st.mean(xs), st.stdev(xs))


def first_times(s):
    out = {}
    for f, b in zip(s["_findings"], classify_run(s["_findings"])):
        if b in BUGS:
            out[b] = min(out.get(b, 1e9), f["t"])
    return out


def fmt_t(t):
    return f"{t:.0f}s" if t < 120 else f"{t / 60:.1f}min"


def tables(runs):
    lines = []
    n = {k: len(v) for k, v in runs.items()}
    lines.append(f"完成的轮次：" + "，".join(f"{k}={n.get(k, 0)}" for k, *_ in CONFIGS) + "\n")
    base = st.mean(s["coverage_pct"] for _, s in runs.get("sqlancer", [])) if runs.get("sqlancer") else None
    base_final = [s["coverage_pct"] for _, s in runs.get("sqlancer", [])]
    lines.append("### 表 5-2 30 分钟语句覆盖率（均值 ± 标准差）\n")
    lines.append("| 配置 | 覆盖率 % | 覆盖语句数 | 相对基线 | 执行语句数 | 达到基线最终覆盖率用时 |")
    lines.append("|---|---|---|---|---|---|")
    for key, label, *_ in CONFIGS:
        rs = [s for _, s in runs.get(key, [])]
        if not rs:
            continue
        cov = [s["coverage_pct"] for s in rs]
        stmts = [s["counters"].get("statements", s["counters"].get("stmts_write", 0) + s["counters"].get("stmts_read", 0)) for s in rs]
        rel = f"{st.mean(cov) / base:.2f}×" if base else "—"
        if key == "sqlancer":
            tt = "—"
        else:
            ts = [time_to(s["coverage_history"], max(base_final)) for s in rs] if base_final else []
            tt = f"≤ {max(ts):.0f} s" if ts and all(t is not None for t in ts) else "—"
        lines.append(f"| {label} | {ms(cov)} | {ms([s['covered_statements'] for s in rs], '{:.0f}')} | {rel} | "
                     f"{ms(stmts, '{:.0f}')} | {tt} |")
    lines.append("\n注：执行语句数对 SQLancer 为其发出的写+读语句数，对 rqfuzz 为情节中执行的语句数；"
                 "覆盖率约每 3 秒采样一次，“达到基线最终覆盖率用时”取 3 轮中最慢的一轮。\n")

    rt = {k: sum(s["counters"].get("ref_timeout", 0) for _, s in v) for k, v in runs.items()}
    lines.append("参考 SQLite 超时（被跳过比较）的情节数，3 轮合计：" + "，".join(f"{k}={v}" for k, v in rt.items()) + "\n")
    lines.append("### 表 5-3 分模块覆盖率（%，各轮均值）\n")
    lines.append("| 模块 | 语句总数 | " + " | ".join(l for k, l, *_ in CONFIGS if runs.get(k)) + " |")
    lines.append("|---|---|" + "---|" * sum(1 for k, *_ in CONFIGS if runs.get(k)))
    pkg_rows = []
    any_run = next(s for v in runs.values() for _, s in v)
    for glabel, prefixes in GROUPS:
        pk = [p for p in any_run["coverage_by_package"] if pkg_in(p, prefixes)]
        total = sum(any_run["coverage_by_package"][p][1] for p in pk)
        vals = {}
        for key, *_ in CONFIGS:
            rs = [s for _, s in runs.get(key, [])]
            if rs:
                vals[key] = st.mean(100 * sum(s["coverage_by_package"][p][0] for p in pk) / total for s in rs)
        pkg_rows.append((glabel, total, vals))
        lines.append(f"| {glabel} | {total} | " + " | ".join(f"{vals[k]:.1f}" for k, *_ in CONFIGS if k in vals) + " |")
    lines.append("")

    lines.append("### 表 5-4 各配置发现的问题（首次发现时间，各轮中位数；括号内为发现该问题的轮数）\n")
    keys = [k for k, *_ in CONFIGS if runs.get(k)]
    lines.append("| 问题 | " + " | ".join(l for k, l, *_ in CONFIGS if runs.get(k)) + " |")
    lines.append("|---|" + "---|" * len(keys))
    per = {k: [first_times(s) for _, s in runs[k]] for k in keys}
    for b in BUGS:
        cells = []
        for k in keys:
            ts = [ft[b] for ft in per[k] if b in ft]
            cells.append(f"{fmt_t(st.median(ts))}（{len(ts)}/{len(per[k])}）" if ts else "—")
        lines.append(f"| {b} | " + " | ".join(cells) + " |")
    lines.append("| 合计（去重） | " + " | ".join(str(len({b for ft in per[k] for b in ft})) for k in keys) + " |")
    lines.append("")
    return "\n".join(lines), pkg_rows


def fig_time(runs):
    grid = [1] + [t for t in range(5, 1801, 5)]
    fig, ax = plt.subplots(figsize=(6.4, 3.6), dpi=200)
    ends = []
    for key, label, color, ls, _ in CONFIGS:
        rs = [s for _, s in runs.get(key, [])]
        if not rs:
            continue
        ys = [[step_at(s["coverage_history"], t) for t in grid] for s in rs]
        mean = [st.mean(c) for c in zip(*ys)]
        if len(rs) > 1:
            ax.fill_between(grid, [min(c) for c in zip(*ys)], [max(c) for c in zip(*ys)], color=color, alpha=0.15, lw=0)
        ax.plot(grid, mean, color=color, ls=ls, lw=1.6, label=label.replace("−", "-"))
        ends.append([mean[-1], label.replace("−", "-"), color])
    ends.sort()
    for i in range(1, len(ends)):  # keep end labels at least 1.6 points apart
        ends[i][0] = max(ends[i][0], ends[i - 1][0] + 1.6)
    for y, label, color in ends:
        ax.annotate(label, (1800, y), xytext=(6, 0), textcoords="offset points", va="center", fontsize=8, color=TEXT)
    ax.set_xscale("log")
    ticks = [1, 10, 60, 300, 1800]
    ax.xaxis.set_major_locator(FixedLocator(ticks))
    ax.xaxis.set_minor_locator(FixedLocator([]))
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: {1: "1 s", 10: "10 s", 60: "1 min", 300: "5 min", 1800: "30 min"}.get(int(v), "")))
    ax.set_xlim(1, 1800)
    ax.set_xlabel("运行时间（对数刻度）")
    ax.set_ylabel("Go 语句覆盖率 (%)")
    ax.grid(True, color=GRID, lw=0.6)
    ax.set_axisbelow(True)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    ax.legend(loc="upper left", frameon=False, fontsize=8)
    fig.tight_layout()
    fig.subplots_adjust(right=0.80)
    fig.savefig(FIG / "fig2_coverage_time.png")
    plt.close(fig)


def fig_pkg(pkg_rows):
    keys = [c for c in CONFIGS if all(c[0] in r[2] for r in pkg_rows)]
    hatches = {"rqfuzz": "", "noguide": "////", "plain": "....", "sqlancer": "xxxx"}
    h, gap = 0.19, 0.02
    fig, ax = plt.subplots(figsize=(6.4, 4.6), dpi=200)
    plt.rcParams["hatch.linewidth"] = 0.6
    rows = list(reversed(pkg_rows))
    for j, (key, label, color, _, _) in enumerate(keys):
        off = (len(keys) - 1 - j - (len(keys) - 1) / 2) * (h + gap)
        ax.barh([i + off for i in range(len(rows))], [r[2][key] for r in rows], height=h, color=color,
                hatch=hatches.get(key, ""), edgecolor="white", linewidth=0, label=label.replace("−", "-"))
    ax.set_yticks(range(len(rows)), [f"{r[0]}\nn={r[1]}" for r in rows], fontsize=8)
    ax.set_xlabel("语句覆盖率 (%)")
    ax.set_xlim(0, 100)
    ax.set_ylim(-0.55, len(rows) - 0.45)
    ax.grid(True, axis="x", color=GRID, lw=0.6)
    ax.set_axisbelow(True)
    for sp in ("top", "right", "left"):
        ax.spines[sp].set_visible(False)
    ax.tick_params(axis="y", length=0)
    ax.legend(loc="lower center", bbox_to_anchor=(0.35, 1.0), ncol=4, frameon=False, fontsize=8, handletextpad=0.4,
              columnspacing=1.0, handlelength=1.6)
    fig.tight_layout()
    fig.savefig(FIG / "fig3_coverage_pkg.png")
    plt.close(fig)


def main():
    runs = load()
    md, pkg_rows = tables(runs)
    (HERE / "results.md").write_text(md, encoding="utf-8")
    fig_time(runs)
    fig_pkg(pkg_rows)
    print(md)


if __name__ == "__main__":
    main()

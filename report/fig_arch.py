"""Figure 1: rqfuzz architecture (drawn with matplotlib so it can be regenerated)."""
import logging
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
plt.rcParams["font.family"] = ["Hiragino Sans GB", "STHeiti"]
fig, ax = plt.subplots(figsize=(12, 6.6), dpi=200)
ax.set_xlim(0, 120); ax.set_ylim(0, 62); ax.axis("off")
GREY = "#444"


def box(x, y, w, h, text, fc="#eef3fb", ec="#3a5a8c", fs=9, bold=False):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.3,rounding_size=1.0", fc=fc, ec=ec, lw=1.2))
    if text:
        ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=fs,
                weight="bold" if bold else "normal", linespacing=1.4)


def arrow(x1, y1, x2, y2, color=GREY, ls="-"):
    ax.annotate("", xy=(x2, y2), xytext=(x1, y1),
                arrowprops=dict(arrowstyle="-|>", color=color, lw=1.2, ls=ls, shrinkA=0, shrinkB=0))


def label(x, y, t, ha="center", color="#333"):
    ax.text(x, y, t, ha=ha, va="bottom", fontsize=8, color=color)


# top row
box(2, 44, 26, 14, "覆盖率引导\n语料库 + 变异\n(body / mode / fault)\n特征权重自适应", fc="#fff4e5", ec="#b7791f")
box(38, 44, 36, 14, "rqlite 感知的情节生成器\nSQL 特性 · API 参数 · 一致性级别\n非确定性槽位 (masked / raw)\n故障注入 · 备份往返")
box(84, 40, 34, 18, "", fc="#f2f8f0", ec="#3f7d3a")
ax.text(101, 55.3, "被测 rqlite 集群（3 节点，Raft）", ha="center", fontsize=9, weight="bold")
for x, lab in [(86, "Leader"), (97.5, "Follower"), (109, "Follower")]:
    box(x, 42, 8, 10.5, f"{lab}\nrqlited\n-cover", fc="white", ec="#3f7d3a", fs=7.5)
arrow(28.3, 51, 37.7, 51); label(33, 51.6, "权重 / 种子")
arrow(74.3, 51, 83.7, 51); label(79, 51.6, "HTTP 请求")

# middle row
box(2, 26, 26, 12, "覆盖率快照\nSIGUSR1 → covdata\n(18,109 条 Go 语句)", fc="#fff4e5", ec="#b7791f")
box(38, 26, 36, 12, "参考实现：单连接 SQLite\n执行同一情节的 masked 形式", fc="#f5f0fb", ec="#6b46c1")
arrow(56, 43.7, 56, 38.3); label(57, 40.3, "同一情节", ha="left")
arrow(15, 38.3, 15, 43.7); label(16, 40.3, "新覆盖块", ha="left")
# coverage feedback path: cluster -> y=22 -> coverage box
ax.plot([88, 88, 15], [39.7, 22, 22], color="#b7791f", lw=1.2, ls="--")
arrow(15, 22, 15, 25.7, color="#b7791f")
label(59, 22.4, "运行中导出覆盖率（不重启节点）", ha="left", color="#8a5a12")

# oracles
box(38, 2, 80, 16, "", fc="#fdf0f0", ec="#c53030")
ax.text(78, 15.4, "多重 oracle", ha="center", fontsize=9, weight="bold")
ors = ["差分\n结果 / 状态码 /\nrows_affected", "副本一致性\n各节点 none\n级别 dump", "崩溃 / 5xx /\n超时", "解析器差分\n/db/sql", "备份往返\nsql / binary"]
for i, t in enumerate(ors):
    box(40 + i * 15.6, 3.5, 13.8, 10, t, fc="white", ec="#c53030", fs=7.5)
arrow(56, 25.7, 56, 18.3)
arrow(110, 39.7, 110, 18.3)
box(2, 2, 26, 16, "发现记录\n→ 重放 / 最小化\n→ 自动归类 (B1–B11)\n→ 提交 issue", fc="#f7f7f7", ec="#555")
arrow(37.7, 10, 28.3, 10)
fig.savefig("figures/fig1_architecture.png", bbox_inches="tight")
print("ok")

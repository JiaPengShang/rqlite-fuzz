# rqfuzz：面向 rqlite 的感知型差分模糊测试

[English](README.md) | **简体中文**

rqfuzz 是一个针对 rqlite 的差分模糊测试工具。被测系统是
[rqlite](https://github.com/rqlite/rqlite) v10.9.0（commit `af38b395`，内嵌 SQLite 3.54.1），
一个用 Raft 复制 SQL 语句、每个节点运行 SQLite 的分布式关系数据库。
在 30 分钟的对比实验中，rqfuzz 的 Go 语句覆盖率是 SQLancer 基线的 2.1 倍，发现了下表 11 个问题中的 10 个，
其中 3 个已提交给 rqlite 并由维护者修复。

仓库包含：

- **rqfuzz**：rqlite 感知的测试情节生成器 + 多重 oracle（与参考 SQLite 的语句级/状态级差分、
  副本一致性、崩溃/HTTP 5xx、解析器差分、备份往返）+ 分布式故障注入 + 覆盖率引导；
- **基线**：把 SQLancer 2.0.0（SQLite 模式）生成的负载回放到 rqlite 集群；
- **对比实验与图表**：等时间（30 分钟 × 3 轮）对比 SQLancer、rqfuzz 及两个消融版本；
- **问题复现**：每个已确认问题的最小复现脚本（Python 与纯 curl 两种）和 issue 草稿。

![rqfuzz 架构](report/figures/fig1_architecture.png)

## 结果

30 分钟语句覆盖率（3 轮均值）：

| 配置 | 覆盖率 | 相对 SQLancer | 发现的问题 |
|---|---|---|---|
| rqfuzz（完整） | 45.8 % | 2.12× | 10 |
| rqfuzz 去掉覆盖率引导 | 45.9 % | 2.12× | 10 |
| rqfuzz 去掉 rqlite 感知特征 | 32.7 % | 1.51× | 6 |
| SQLancer（基线） | 21.6 % | 1.00× | 3 |

提升主要来自 rqlite 感知特征（API 参数、一致性级别、非确定性槽位、故障注入、备份）；在 30 分钟内，
覆盖率引导没有带来可测的差别。分模块覆盖率和各问题的首次发现时间见 [report/results.zh-CN.md](report/results.zh-CN.md)。

![覆盖率随时间变化](report/figures/fig2_coverage_time.png)

### 发现的问题

均在 rqlite v10.9.0 上发现，并用 `experiments/bugs/` 中的脚本复现；状态中的版本是之后复测的版本。

| 编号 | 问题 | 状态 |
|---|---|---|
| B8 | 含 FTS5/FTS4/R*Tree 表的 SQL 备份无法用 `/db/load` 恢复（影子表被重复 CREATE） | 已提交 [rqlite#3131](https://github.com/rqlite/rqlite/issues/3131)，v10.10.0 修复（[#3132](https://github.com/rqlite/rqlite/pull/3132)） |
| B6 | 结果含 ±Inf 时整个 HTTP 响应 500，但写入已提交；之后读这列的查询都 500 | 已提交 [rqlite#3135](https://github.com/rqlite/rqlite/issues/3135)，v10.10.0 修复（[#3136](https://github.com/rqlite/rqlite/pull/3136)） |
| B11 | DATETIME 列写入年份 > 9999 的整数时间戳后，返回该列的任何查询整体失败（`Time.MarshalText`） | 已提交 [rqlite#3142](https://github.com/rqlite/rqlite/issues/3142)，v10.10.1 修复（[#3143](https://github.com/rqlite/rqlite/pull/3143)） |
| B9 | 表中已用到最大 rowid 后，SQLite 随机选下一个 rowid，各副本选的不一样 → 副本静默不一致 | 上游已知缺口（列在 [#3134](https://github.com/rqlite/rqlite/pull/3134) 的设计文档中） |
| B1 | `PRAGMA locking_mode=EXCLUSIVE` 被放行，下一次写入使所有节点 fatal 退出 | 已写好 issue 草稿，尚未提交 |
| B5 | `?noparse` 下带 RETURNING 的语句返回上一条语句的 `rows_affected` | 上游已在 v10.9.1 修复 |
| B10 | GROUP BY 中的 `random()` 被改写成字面量，SQLite 把它折叠后变成按第 1 列分组 | v10.10.0 写语句已修复（[#3134](https://github.com/rqlite/rqlite/pull/3134)），强一致读上仍能复现 |
| B2 | 数字分隔符 `1_000` 被拆成 `1 AS _000` | v10.10.0 写语句已修复；解析器修复在 [rqlite/sql#118](https://github.com/rqlite/sql/pull/118)（未合并） |
| B7 | `LIMIT a, b` 被改写成 `LIMIT a OFFSET b`（偏移/条数对调） | 同 B2 |
| B3 | 解析失败的语句不做 `random()` 改写 → 副本不一致 | v10.10.0 写语句已修复；相关语法 rqlite/sql#118 都已覆盖 |
| B4 | 解析失败时 RETURNING 结果被静默丢弃 | 与 [#2394](https://github.com/rqlite/rqlite/issues/2394) 重复，通用修复 [#2395](https://github.com/rqlite/rqlite/pull/2395) 未合并 |

rqlite 的更新日志在 B8 和 B11 两条中致谢了报告者。严重性、issue 草稿和不提交的原因见 [issues/README.md](issues/README.md)（英文）。

## 目录结构

| 路径 | 内容 |
|---|---|
| `rqfuzz/cluster.py` | 启动/停止/杀死/重启/全新重加入 3 节点集群，导出覆盖率 |
| `rqfuzz/generator.py` | 情节生成器：schema 种子 + 请求序列，49 个可加权特征 |
| `rqfuzz/fuzzer.py` | 主循环与各 oracle、语料库变异、特征权重自适应 |
| `rqfuzz/coverage.py` | 通过 SIGUSR1 让节点写出覆盖率计数器，合并为“已覆盖语句块”集合 |
| `rqfuzz/baseline_sqlancer.py` | SQLancer 基线：生成测试数据库并回放到 rqlite |
| `rqfuzz/replay.py` | 按记录的种子重放某条发现（详细输出） |
| `rqfuzz/triage.py` | 把发现归类到根因问题 B1–B11（另有已知限制、环境、噪声等类别） |
| `experiments/bugs/` | 每个问题的最小复现（Python） |
| `experiments/replay_trace.py` | 重放基线的语句记录并用 delta debugging 最小化 |
| `experiments/check_converge_wait.py` | 验证副本一致性检查的等待条件（`old` 参数为修正前的条件，会读到旧数据） |
| `experiments/probe_fault_stale.py` | 针对“故障后副本不一致”的探针（结论：这些不一致来自 oracle 自身的等待条件） |
| `issues/` | 问题汇总、提交给 rqlite 的 issue 草稿（英文）与纯 curl 复现脚本 |
| `patches/zz_coverage_hook.go` | 编译进 rqlited 的覆盖率导出钩子 |
| `scripts/build.sh` | 编译普通版与覆盖率插桩版 rqlited |
| `scripts/run_experiments.sh` | 对比实验（4 种配置并行，重复多轮） |
| `report/` | 统计与作图脚本（`analyze.py`、`fig_arch.py`）、Word 生成脚本（`build_docx.py`）、图和统计结果 |
| `runs/exp/`、`runs/exp2/` | 两次对比实验每轮的汇总（`summary.json`；原始发现记录较大，不随仓库提交） |

报告正文不放在仓库中。

## 环境

在 macOS（Apple Silicon）上开发和运行，需要：

- Go 1.27（编译 rqlite）、Python 3.14、Java 21 + Maven（仅基线需要，用于编译 SQLancer）；
- `python -m venv .venv && .venv/bin/pip install -r requirements.txt`；
- 被测源码放在 `third_party/`（不随仓库提交）：
  - `third_party/rqlite`：rqlite 源码，检出 commit `af38b3957c9a805be66ac7e3e0df3b866004d13c`，
    并把该 commit 写入 `third_party/rqlite/.commit`；
  - `third_party/sqlancer`：SQLancer 2.0.0 源码，`mvn package -DskipTests` 后得到
    `target/sqlancer-2.0.0.jar`。

集群数据默认放在内存盘 `/Volumes/rqram`（写延迟约 0.8 ms，磁盘上约 22 ms），重启后需要重新创建：

```bash
diskutil erasevolume APFS rqram $(hdiutil attach -nomount ram://4194304)
```

也可以用环境变量 `RQFUZZ_DATA` 指定其他目录。

## 使用

```bash
scripts/build.sh                                            # 编译 bin/rqlited 与 bin/rqlited-cov
.venv/bin/python -m rqfuzz.fuzzer --minutes 30 --out runs/my-run --seed 1
.venv/bin/python -m rqfuzz.baseline_sqlancer --minutes 30 --out runs/my-baseline --seed 1
.venv/bin/python -m rqfuzz.triage runs/my-run runs/my-baseline   # 按根因归类
.venv/bin/python -m rqfuzz.replay runs/my-run/findings.jsonl --match divergence
.venv/bin/python experiments/bugs/b9_max_rowid_divergence.py      # 复现某个问题
```

消融开关：`--no-guidance` 关闭覆盖率引导，`--plain` 关闭 17 个 rqlite 感知特征。

运行对比实验（约 90 分钟）并生成表格与图：

```bash
scripts/run_experiments.sh 30 3 runs/exp2
.venv/bin/python report/analyze.py runs/exp2 --lang zh    # 中文：report/results.zh-CN.md、report/figures/
.venv/bin/python report/analyze.py runs/exp2              # 英文：report/results.md、report/figures/en/
.venv/bin/python report/fig_arch.py --lang zh             # 架构图（不加 --lang 为英文版）
```

只用仓库中的 `summary.json` 也能复现覆盖率表格和图；问题首次发现时间表还需要实验运行时写出的原始 `findings.jsonl`。

## 端口

每个集群占用 `base_port` 起的 6 个端口（3 节点 × HTTP/Raft）。对比实验使用 4101、4201、4301、4401，
问题复现脚本使用 48xx，`rqfuzz.replay` 默认 4701，同时运行时注意不要冲突。

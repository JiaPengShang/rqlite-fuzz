# rqfuzz：面向 rqlite 的感知型差分模糊测试

rqfuzz 是一个针对 rqlite 的差分模糊测试工具。被测系统是
[rqlite](https://github.com/rqlite/rqlite) v10.9.0（commit `af38b395`，内嵌 SQLite 3.54.1），
一个用 Raft 复制 SQL 语句、每个节点运行 SQLite 的分布式关系数据库。

仓库包含：

- **rqfuzz**：rqlite 感知的测试情节生成器 + 多重 oracle（与参考 SQLite 的语句级/状态级差分、
  副本一致性、崩溃/HTTP 5xx、解析器差分、备份往返）+ 分布式故障注入 + 覆盖率引导；
- **基线**：把 SQLancer 2.0.0（SQLite 模式）生成的负载回放到 rqlite 集群；
- **对比实验与图表**：等时间（30 分钟 × 3 轮）对比 SQLancer、rqfuzz 及两个消融版本；
- **问题复现**：每个已确认问题的最小复现脚本（Python 与纯 curl 两种）和 issue 草稿。

报告正文含小组成员的个人信息，不放在仓库中；`report/` 下只有作图、统计和排版脚本。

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
| `experiments/probe_fault_stale.py` | 针对“故障后副本不一致”的探针（结论见报告 5.3 节） |
| `issues/` | 提交给 rqlite 的 issue 草稿（英文）与纯 curl 复现脚本 |
| `patches/zz_coverage_hook.go` | 编译进 rqlited 的覆盖率导出钩子 |
| `scripts/build.sh` | 编译普通版与覆盖率插桩版 rqlited |
| `scripts/run_experiments.sh` | 对比实验（4 种配置并行，重复多轮） |
| `report/` | 统计与作图脚本（`analyze.py`、`fig_arch.py`）、Word 生成脚本、图和统计结果 |
| `runs/exp/`、`runs/exp2/` | 两次对比实验每轮的汇总（`summary.json`；原始发现记录较大，不随仓库提交） |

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

复现报告第 5 章的对比实验（约 90 分钟）并生成表格与图：

```bash
scripts/run_experiments.sh 30 3 runs/exp2
.venv/bin/python report/analyze.py runs/exp2
.venv/bin/python report/build_docx.py
```

## 端口

每个集群占用 `base_port` 起的 6 个端口（3 节点 × HTTP/Raft）。对比实验使用 4101、4201、4301、4401，
问题复现脚本使用 48xx，`rqfuzz.replay` 默认 4701，同时运行时注意不要冲突。

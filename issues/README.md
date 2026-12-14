# 发现的问题与提交计划（rqlite v10.9.0, commit af38b395）

每个问题都有：最小复现（`experiments/bugs/b*.py`，Python + 3 节点集群）和 curl 版复现（`issues/repro/*.sh`，用未插桩的 `bin/rqlited` 验证过）。
重复检查：GitHub issue/PR 搜索 + rqlite 文档（rqlite.io 仓库）全文检索，日期 2026-12-09。

## 建议提交（新问题，未发现重复）

| 编号 | 问题 | 严重性 | 发现者 | 草稿 |
|---|---|---|---|---|
| B9 | 表中已用到最大 rowid 后，SQLite 随机选下一个 rowid，各副本选的不一样 → 副本静默不一致 | 高（数据不一致） | SQLancer 基线（R*Tree 场景），经 delta-debugging 最小化 | `B9_max_rowid_divergence.md` |
| B8 | 含 FTS5/FTS4/R*Tree 表的 SQL 备份无法用 /db/load 恢复（影子表被重复 CREATE） | 中高（备份不可恢复） | rqfuzz（备份往返 oracle） | `B8_virtual_table_sql_backup.md` |
| B1 | `PRAGMA locking_mode=EXCLUSIVE` 被放行，下一次写入使所有节点 fatal 退出 | 高（整个集群不可用） | SQLancer 基线 | `B1_locking_mode_exclusive.md` |
| B6 | 结果含 ±Inf 时整个 HTTP 响应 500，但写入已提交；之后读这列的查询都 500 | 中 | rqfuzz 与 SQLancer 基线都发现了 | `B6_infinite_real_http500.md` |
| B5 | `?noparse` 下带 RETURNING 的语句返回上一条语句的 rows_affected | 中低 | rqfuzz | `B5_noparse_returning_rows_affected.md` |
| B10 | GROUP BY 中的 random() 被改写成字面量，SQLite 把“字面量 IS NOT NULL”折叠成 1 → 变成按第 1 列分组：静默写入与 SQLite 不同的数据，或合法语句报错 | 中低 | rqfuzz（masked 差分） | `B10_groupby_random_rewrite.md` |
| B11 | DATETIME 列写入年份 > 9999 的整数时间戳后，返回该列的任何查询整体失败（Time.MarshalText） | 中 | rqfuzz（masked 差分） | `B11_datetime_year_out_of_range.md` |

**已提交**：B8 → [rqlite #3131](https://github.com/rqlite/rqlite/issues/3131)（2026-12-10，v10.9.1 上复测通过）。

**2026-12-11**：维护者 otoolep 已确认 B8，并创建修复 PR #3132（未合并）。B9 在 PR #3134 的设计文档中被列为已知缺口，不再提交；B10 会随 PR #3134 在写语句上消失，暂不提交。

**2026-12-11**：B6 已提交 → [rqlite #3135](https://github.com/rqlite/rqlite/issues/3135)（v10.9.1 上复测通过）。

**2026-12-11（晚）**：B8（PR #3132，otoolep）和 B6（PR #3136，Twiink 编写、otoolep 合并）都已修复并关闭，随 v10.10.0 发布；更新日志在 B8 一条感谢了 @JiaPengShang。之后提交前改为在 v10.10.0 上复测。

**2026-12-11（v10.10.0 复测）**：已修复 B5（从 v10.9.1 起）、B6、B8；写语句已修复 B2、B3、B7、B10（B2、B7、B10 在强一致读上仍能复现）；仍能复现 B4、B9、B11；B1 未复测。B5 不再提交。B11 草稿已按 v10.10.0 重写，补充了毫秒时间戳的场景。

**2026-12-11**：B11 已提交 → [rqlite #3142](https://github.com/rqlite/rqlite/issues/3142)（v10.10.0 上复测通过）。当天由 otoolep 的 [PR #3143](https://github.com/rqlite/rqlite/pull/3143) 修复并关闭（已合并到主分支，列入 v10.10.1 更新日志，尚未发布）。

剩余的建议顺序：B1（一次提一两个，间隔一段时间，避免刷屏）。

B1 的说明：按 rqlite 的 SECURITY.md，崩溃类报告欢迎直接提 issue；需要有写权限才能触发，按"健壮性 bug"描述，不写成攻击。也可以改走 GitHub Security 私下报告，由你决定。

## 不提交（已知 / 重复 / 正在修复）

| 编号 | 问题 | 不提交的原因 |
|---|---|---|
| B2 | 数字分隔符 `1_000` 被拆成 `1 AS _000`，含 random() 的写/strong 读结果错误 | rqlite/sql PR #118（2026-12-07 开，未合并）"Scan digit separators" 已在修。我们独立发现，可在报告中作为"被上游修复印证"的证据 |
| B7 | `LIMIT a, b` 被改写成 `LIMIT a OFFSET b`（偏移/条数对调） | 同上，PR #118 "Preserve comma-form LIMIT" |
| B3 | 解析失败 → random() 不改写 → 副本不一致（聚合 ORDER BY、temp. 限定名、数字分隔符） | 具体语法 PR #118 都修了（我们收集的 2284 条解析失败语句在 PR 版解析器下全部通过）。"解析失败时静默放行"的机制问题可作为后续建议，暂不提 |
| B4 | 解析失败时 RETURNING 结果被静默丢弃 | 重复：#2394（已关），通用修复 PR #2395 仍开着 |
| S1 | 别的连接改了 schema 后，`PRAGMA index_list` 第一次返回空 | SQLite 自身行为（纯 SQLite 两个连接也一样），不是 rqlite 的 bug |
| — | DATETIME 列的值被转成 RFC3339 / `0001-01-01T00:00:00Z` | 已知：#1658（open） |
| — | 非 BLOB 列中的 BLOB 返回有损文本；BOOLEAN 列 -3 → false | 驱动按声明类型转换，属于设计（#1701 / #3047 vtypes）；不提 |
| — | ORDER BY random()、DEFAULT/触发器中的 random、randomblob(?)、noparse 关闭改写 | 文档已声明的限制 |

## 提交方式

用 `gh issue create -R rqlite/rqlite --title ... --body-file ...`（账号 JiaPengShang）。每条都要你先确认。

## 提交前检查（2026-12-10）

- **版本**：v10.9.1 已发布（只修 #3127）。提交前先在 v10.9.1 上复测，并更新草稿里的版本号。
- **B5**：v10.9.1 改了 `rows_affected` 的计算（#3127），必须复测后再决定是否提交。
- **B9**：与 #3092（维护者的设想：用 VFS 固定 SQLite 的随机数）相关，草稿中已引用。
- 维护者看重报告者本人的回复：提交后要自己看懂并回答评论。
- **issue 模板的要求**：给出完整复现步骤；指出源码问题时附具体行的链接（用 commit 固定链接）。B8 已满足，其余草稿提交前要补。

---
name: clickzetta-singsight-operate
description: "SingSight AI Agent 可观测与评估：查询 Trace/Span、编写 SQL 评估步骤、管理评估器和数据集、调度评估任务、重跑和比较历史运行，通过 Open API 下载冻结样本到本地执行 Agent、回报执行结果、比较原始 Trace 或历史回放轮次。用户需要 SingSight 排障、评估、数据集回放或版本回归验证时使用。"
---

# SingSight

不依赖 MCP server，用两类命令完成 SingSight 的 Trace 分析和评估：

- **SQL 查询**：`singsight.py sql` 调用 `cz-cli sql`，并固定使用项目绑定的 cz-cli profile、workspace 和 schema（只读）。
- **Open API**：`singsight.py` 的其余子命令调用 SingSight Open API（评估、评估器、数据集、样本回放和比较）。

下文 `ss` 指本 skill 目录下的 `scripts/singsight.py`（`python3 <skill_dir>/scripts/singsight.py`，需要 Python 3.11+）。

## 开始前

1. 运行 `ss config`。报 `SINGSIGHT_NOT_CONFIGURED` 时，让用户按 [references/config.example.toml](references/config.example.toml) 创建 `~/.clickzetta/singsight.toml`（权限 600），不要替用户编造 API Key。
2. 需要 SQL 查询时，运行 `ss schema-context` 获取项目 schema、表结构、分区键和查询规则（缓存 24 小时，`--refresh` 强制刷新）。返回的 `queryRules` 是为 MCP 写的，其中的工具名按下表换成本 skill 的命令。纯 Open API 回放不需要 cz-cli 或 schema 查询。

## 命令

| 命令 | 作用 | 对应 MCP tool |
|---|---|---|
| `ss sql "<SQL>"` / `ss sql -f q.sql` | 只读 SQL，经 cz-cli 执行 | `LH_execute_query` |
| `ss schema-context` | schema、表、字段、查询规则 | `singsight_schema_context` |
| `ss filter-options [--filter F]` | 各筛选维度候选值（每维最多 100） | `singsight_list_filter_options` |
| `ss preview (--filter F \| --dataset-id N)` | 按评估语义预览命中数量和样本 | `singsight_preview_eval_scope` |
| `ss evaluators [--page --page-size]` | 可用评估器 | `singsight_list_evaluators` |
| `ss create-evaluator --spec S [--yes]` | 创建自定义多步骤评估器（写） | `singsight_create_custom_evaluator` |
| `ss trigger-eval --name --evaluator-id (--filter F \| --dataset-id N) [--no-run] [--yes]` | 可用 `--no-run` 仅创建，否则创建并启动评估，消耗配额（写） | `singsight_trigger_eval` |
| `ss trigger-eval --name --evaluator-id --schedule S [--filter F \| --dataset-id N] [--run-now] [--yes]` | 创建定时任务，可用 `--run-now` 额外执行一次 | 无 |
| `ss schedule-preview --schedule S [--count N]` | 预览触发时间和数据窗口 | 无 |
| `ss update-schedule JOB --schedule S [--yes]` | 更新调度 | 无 |
| `ss pause-schedule JOB [--yes]` / `ss resume-schedule JOB [--yes]` | 暂停或恢复调度 | 无 |
| `ss rerun JOB [--source-run-id R] [--yes]` | 重跑，可复用历史窗口 | 无 |
| `ss stop-eval JOB [--yes]` | 停止排队或执行中的运行 | 无 |
| `ss eval-runs JOB [--page --page-size]` | 查看运行历史和评分摘要 | 无 |
| `ss eval-run JOB RUN` | 查看指定运行和评估器快照 | 无 |
| `ss eval-status JOB [--wait SEC]` | 评估状态、当前步骤、错误 | `singsight_get_eval_status` |
| `ss eval-jobs [--page --page-size]` | 评估任务列表 | `singsight_list_eval_jobs` |
| `ss eval-results JOB [--run-id R --order-by F --order ASC\|DESC --min-score --max-score --service-name --page --page-size]` | 逐条评估结果（分数、理由） | 无（MCP 未提供） |
| `ss datasets` | 评估数据集列表（含 datasetTag） | `singsight_list_datasets` |
| `ss create-dataset --name [--kind TRACE\|GOLDEN\|LEGACY --tag --description] [--yes]` | 创建空数据集；省略 kind 保持 LEGACY（写） | `singsight_create_dataset` |
| `ss dataset-defaults [--yes]` | 幂等初始化项目默认 Golden/Trace 集合（写） | 无 |
| `ss add-traces DS (--eval-job-id J [--job-scope --run-id --min-score --max-score] \| --trace-ids IDS) [--yes]` | 异步导入 Trace（写，可重试） | `singsight_add_traces_to_dataset` |
| `ss import-status IMPORT [--wait SEC]` | 导入状态 | `singsight_get_dataset_import_status` |
| `ss delete-eval-job JOB [--yes]` | 删除没有活跃运行的评估任务及其历史（写，不可恢复） | 无 |
| `ss delete-dataset DS [--yes]` | 删除数据集及其 Trace 快照（写，不可恢复） | 无 |
| `ss delete-evaluator ID [--yes]` | 删除自定义评估器（写，不可恢复） | 无 |

`--filter`、`--spec`、`--evaluator-params` 接受内联 JSON、`@文件路径` 或 `-`（stdin）。filter 写法见 [references/filter.md](references/filter.md)。`--trace-ids` 接受逗号分隔列表或 `@文件`。多项目时加 `--project NAME`。

## 样本回放与版本比较

使用 [references/replay.md](references/replay.md) 完成下载、本地执行、状态恢复和比较。命令均使用项目 Access Key 换取 JWT，无需另配 Token。

| 命令 | 作用 |
|---|---|
| `ss dataset-items DS [--query TEXT --status STATUS --source TRACE\|MANUAL]` | 查询样本；完整内容可用 `--full`，避免把截断摘要用于编辑 |
| `ss dataset-stats DS` / `ss dataset-trace-spans DS TRACE_ID` | 样本状态计数 / 原始 Trace 快照，用于标注 |
| `ss save-dataset-item DS --spec @sample.json [--item-id ID] [--yes]` | GOLDEN/LEGACY 新增人工用例；编辑所有类型的已有样本需完整 input 与 revision，spec 可含 status |
| `ss dataset-item-status DS --items @refs.json --status CONFIRMED\|DRAFT\|ARCHIVED [--yes]` | 批量确认标注、转草稿或归档；refs 为 1—100 个 `{id,revision}` |
| `ss collect-dataset-items SOURCE_DS --target-dataset-id GOLDEN_DS --items @refs.json [--yes]` | 将已标注样本收录到 Golden，保留来源；不改源样本 |
| `ss replay-create --dataset-id DS --agent-version V --idempotency-key K` | 创建冻结轮次；可传 `--item-ids` 或 `--source-run-id` |
| `ss replay-runs --dataset-id DS` / `ss replay-status RUN [--wait SEC]` | 轮次列表 / 状态 |
| `ss replay-items RUN` / `ss replay-export RUN --output samples.json` | 分页读取执行输入 / 完整下载所有页，不截断输入，不含金标 |
| `ss replay-execute --manifest samples.json --adapter my_agent:run --journal run.json` | 用本地 adapter 执行、登记 attempt、回报成功/失败并结束批次 |
| `ss replay-attempts RUN` / `ss replay-attempt-create RUN --item-id ITEM` | 查执行记录 / 显式登记重试 |
| `ss replay-attempt-finish RUN ATTEMPT --status STATUS [--trace-id ID --error-message TEXT]` | 补报已有执行结果，不再调用 Agent |
| `ss replay-complete RUN` / `ss replay-reconcile RUN` | 声明执行结束 / 重新对账 |
| `ss comparison-create --current-run-id RUN --evaluator-id ID [--baseline-run-id RUN]` | 用同一评分配置评估两侧；不传基线轮次表示原始 Trace |
| `ss comparisons --dataset-id DS` / `ss comparison-status ID [--wait SEC]` | 比较列表 / 汇总 |
| `ss comparison-items ID [--verdict REGRESSED]` / `ss comparison-spans ID ITEM --side CURRENT` | 逐样本分数变化 / 冻结 Trace 下钻 |

回放写命令默认 dry run，`--yes` 执行。先展示指定项目、冻结轮次/样本数、Agent 版本、adapter、比较基线和评分口径。用户已授权完整回放时，在该范围内执行登记、回调和结束批次，不逐条重复确认；授权不覆盖额外样本、未知 adapter 或新的评分配置。只读下载可直接执行。

数据集类型约束及默认集合→导入→标注→收录的完整命令见 [references/datasets.md](references/datasets.md)。TRACE 只新增真实 Trace 收藏/导入；已有 TRACE 人工样本继续可读、可编辑、可归档和收录，但不能通过新建接口再新增。GOLDEN 支持人工创建与明确收录，不直接导入原始 Trace；LEGACY 保持通用行为。来源和确认是独立信息：确认 TRACE 标注不代表已加入 Golden。遇到 HTTP 409/code 8106，按错误引导用户选择工作流，不自动切换集合、伪造 Trace 来源或重试同一写入。

`replay-execute` 只接受与服务端冻结内容一致的导出文件；已有 attempt 或本地 journal 时拒绝整批重跑。恢复时先查 `replay-attempts` 和 journal，用 `replay-attempt-finish` 补报；新执行需显式创建新 attempt。不要因为回调超时再次调用 Agent。导出/执行接口不存在时，报告服务版本不支持，不能回退到重放截断的 Trace 预览。

## 必须遵守

- **SQL**：只查 `schema-context` 返回的 schema 下的表；`ai_agent_trace_detail` 必须带 `event_time` 范围，`ai_agent_eval_dataset_detail` 必须带 `dataset_tag = '<datasetTag>'`；明细查询加 `LIMIT`，不超过 100。不要用 `--write`，本 skill 只读。
- **写操作**（`create-evaluator`、`trigger-eval`、`rerun`、`stop-eval`、`update-schedule`、`pause-schedule`、`resume-schedule`、`create-dataset`、`dataset-defaults`、`save-dataset-item`、`dataset-item-status`、`collect-dataset-items`、`add-traces` 和三个 `delete-*`）：先不带 `--yes` 运行，得到 `dry_run` 请求体；把关键参数（名称、评估器、数据源、样本量）给用户确认后，再用完全相同的参数加 `--yes` 执行。
- **删除**只在用户明确要求删除某个对象时执行。dry run 返回 `target`（名称、状态、Trace 数等）和 `irreversible: true`，逐个向用户确认目标后再加 `--yes`。依赖顺序是评估任务 → 数据集 → 评估器：仍被评估任务引用的数据集或评估器会被拒绝（`TARGET_IN_USE`，返回引用它的 job id）；内置评估器不能删除；未结束的评估任务和有导入进行中的数据集也会被拒绝（`TARGET_BUSY`）。删除评估任务只删除任务记录，Lakehouse 中已写入的评估结果明细不会清理。
- 创建评估器前按 [编写指南](references/evaluator-authoring.md) 核对变量、输出格式、分数范围和步骤。SQL 步骤仅适用于自定义评估器和 TRACE 粒度的线上 Trace 任务。
- 定时任务按 [调度指南](references/schedule.md) 先执行 `schedule-preview`，说明频率、窗口及每次消耗的配额。调度过滤器不含时间，预览样本时补上最近完整窗口。修改或恢复调度会变更负责人。定时任务导入样本使用 `RESULTS` 和 `--run-id`。
- `eval-results` 及 `add-traces --job-scope RESULTS` 默认取最近一次 COMPLETE 运行。重跑使用当前评估器配置，对比前检查 `promptHash`。删除任务会同时删除运行历史。
- **触发评估前**用同一个 filter 或 dataset_id 运行 `ss preview`，把命中数量告诉用户。`sampledTraces=0` 时停止执行并说明没有可评估的 Trace；人工金标通过回放采集新输出后再比较。任务 `COMPLETE` 只表示运行结束，仍须核对 `eval-runs` 的 `unitCount/errorCount` 和逐条结果，空结果不能报告为评分通过。
- **不要自己拼评估 SQL**；评估只通过 `trigger-eval`。
- **向数据集加 Trace** 优先用 `--eval-job-id`（如只收低分样本 `--max-score 0.5`）；`--trace-ids` 最多 100 条，只用于少量手工挑选的 Trace，不要把 SQL 查出的大批 trace_id 逐个传入。
- **时间**一律用带时区的 UTC ISO 8601（如 `2026-11-19T00:00:00Z`）；SQL 比较 `event_time` 时用 `CAST('2026-11-19T00:00:00Z' AS TIMESTAMP_LTZ)`。无时区的 `TIMESTAMP '...'` 会按 Lakehouse 会话时区解释，不能当作 UTC；向用户展示时说明时区。

## 输出约定

- 成功：stdout 一行 JSON `{"success": true, "data": ...}`。列表超过 100 项或字符串超过 4000 字符会截断并带 `"truncated": true`。
- 结果超过 48KB（`--max-bytes` 可调）或使用 `--full` 时，完整结果写入缓存目录文件，stdout 只返回 `output_file`；用 `jq`/`grep` 读取需要的部分，不要整份打印。
- 失败：stderr 一行 JSON `{"success": false, "code", "message", "retryable", "next_action"}`；参数错误退出码 2，其他错误 1。`retryable: true` 的只读请求可以重试一次；回放写入的结果不明确时先查状态，不自动重试 Agent 或新建比较。
- `replay-export --output` 写完整执行清单，`replay-execute --journal` 写执行台账，均为 600 权限且拒绝覆盖已有文件，不受摘要输出截断限制。执行 adapter 的 stdout 转到 stderr，最终 stdout 仍是 JSON；adapter 自身应避免输出凭证。
- `ss sql` 直接透传 cz-cli 的输出和退出码。

## 常见流程

详细步骤和示例命令见 [references/workflows.md](references/workflows.md)：

1. **Trace 排障**：SQL 定位失败 Trace → 用 `trace_id` + `parent_span_id` 重建因果链 → 报告 root Span、直接子 Span、最底层失败 Span 的 `span_name`。
2. **线上评估**：`filter-options` 构造 filter → `preview` → 选评估器（或新建）→ `trigger-eval` → `eval-status --wait` → `eval-results`。
3. **数据集回归**：`create-dataset` → `add-traces --eval-job-id` → `import-status --wait` → `preview --dataset-id` → `trigger-eval --dataset-id` → 对比前后 `eval-results`。
4. **Agent 回放回归**：`replay-create` → `replay-export` → `replay-execute` → `replay-status --wait` → `comparison-create` → `comparison-status` / `comparison-items`。完整示例见 [replay.md](references/replay.md)。

## FAQ

| Issue | Cause | Solution |
|---|---|---|
| `SINGSIGHT_NOT_CONFIGURED` | No config file, unknown project, or missing key | Create `~/.clickzetta/singsight.toml`; pass `--project` |
| `UPSTREAM_AUTH_ERROR` / HTTP 401 | Ingest key used, or key revoked | Use an Access key from the project's API Keys settings |
| `ss sql` reads the wrong data | cz-cli profile points at another workspace | Set `workspace` in the project config; it overrides the profile |
| `WRITE_NOT_ALLOWED` from cz-cli | SQL is not read-only | This skill does not write to Lakehouse; use Open API commands |
| add-traces rejected: job is based on a dataset | Source eval job evaluated a dataset | Use a live-trace eval job, or evaluate that dataset directly |
| `TARGET_IN_USE` on delete | Eval jobs still reference the dataset or evaluator | Delete those jobs first |
| `NOT_SCHEDULED` | The job is manual | Use `rerun`, or create a scheduled job with `trigger-eval --schedule` |
| `TARGET_NOT_ACTIVE` / `TARGET_NOT_PAUSED` | Pausing a schedule that is not active, or resuming one that is not paused | Check `scheduleStatus` with `eval-status` |
| Scheduled runs are all `SKIPPED` | Each run takes longer than the interval between fires | Lower the frequency with `update-schedule`, or recreate the job with a lower `--sampling-rate` |
| `TARGET_BUSY` on rerun | The job already has a queued or running run | `eval-status --wait`, or `stop-eval`, then rerun |
| Every result of a run is `PARSE_ERROR` | The model returned nothing (often a wrong or unavailable LLM evaluation model) | Check `aiModel` in `eval-run`, fix the project's LLM evaluation model, then rerun; see [failure handling](references/evaluator-authoring.md#8-failure-handling) |
| Scores are unstable or the judge misses evidence | Vague rule, no anchors, or extraction mixed with judgment | Add an explicit output contract, rubric anchors and evidence requirement; see [the prompt contract](references/evaluator-authoring.md#3-step-prompt-contract) |
| A variable is missing or unavailable | Wrong variable for the step kind or job type | Check [the variable tables](references/evaluator-authoring.md#4-variables); replay variables are dataset-replay only |
| SQL step rejected on save or job create | Script contract violation, or a non-TRACE/non-live/built-in target | See [SQL steps](references/evaluator-authoring.md#7-sql-steps); use a custom evaluator and a TRACE live-trace job |

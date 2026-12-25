# 数据集维护与类型边界

| 类型 | 新增方式 | 维护与回放 |
|---|---|---|
| TRACE | 从真实 Trace 收藏/导入；不接受人工新增 | 可补答案、确认标注、归档、明确收录 Golden；历史人工样本仍可编辑与回放 |
| GOLDEN | 人工创建，或收录已标注样本；不直接导入原始 Trace | 正式回归集合，新回放仅 CONFIRMED |
| LEGACY | 保持历史人工新增和 Trace 导入 | 未归档项仍可回放，原 API 缺省类型不变 |

`originalTraceId` 表示真实来源，`status` 表示标注状态，`kind` 表示集合用途；不把 CONFIRMED 当成集合迁移，也不伪造 originalTraceId。下列 ID 都来自响应，数字仅为示例，执行前核对当前项目和目标。

## 金标与 Trace 评估的区别

`preview --dataset-id` / `trigger-eval --dataset-id` 评估集合内已有的 Trace 快照，不会执行人工用例，也不把 `expectedOutput` 当成实际输出。纯人工 Golden Set 预览为 0 时，不要启动空评估或把 `COMPLETE` 当作验证通过。人工金标使用 `replay-create` → `replay-export` → `replay-execute`，采集本地执行器产生的真实遥测，等到轮次 `SEALED` 后 `comparison-create` 评分；逐条核对分数、理由和覆盖数，见 [replay.md](replay.md)。

采集接收、Trace 可查询和回放对账是不同阶段。动态表按项目已有调度刷新，不能因为 OTLP 返回 200 就认定 Trace 已可用；在同一批 Trace ID 上有界等待查询/对账，不要因此重复发送遥测或重新执行 Agent。

## 默认集合与真实 Trace

```bash
ss dataset-defaults
# 展示计划并确认后，完全相同参数加 --yes；响应中按 defaultKey=TRACE/GOLDEN 选 ID。
ss datasets
ss create-dataset --name '专用候选集' --kind TRACE
ss create-dataset --name '正式回归集' --kind GOLDEN
ss add-traces 42 --eval-job-id 10 --job-scope RESULTS
# 上述写命令都是 dry-run；用户确认后加 --yes。
ss import-status 18 --wait 120
ss dataset-items 42 --source TRACE --status DRAFT --full
ss dataset-trace-spans 42 0123456789abcdef0123456789abcdef --full
```

优先从线上评估任务导入；少量选择可用 `add-traces 42 --trace-ids @trace-ids.json`，最多 100 条。不得向 GOLDEN 直接 add-traces。导入完成后读取**完整**样本 input 与当前 revision，用于标注；不要把 preview/截断摘要当完整输入。

## 编辑标注、确认并明确收录

`annotation.json` 保留读取到的完整 input、任意 metadata，只改变用户明确要求的字段：

```json
{"input":[{"role":"user","content":"原始问题"}],"expectedOutput":"正确答案或判定标准","metadata":{"tags":["回归,标注"]},"revision":3}
```

```bash
ss save-dataset-item 42 --item-id sample_from_response --spec @annotation.json
# 确认后用 --yes，成功会增加 revision；再次读取拿到最新 revision。
ss dataset-items 42 --full
ss dataset-item-status 42 --items @refs.json --status CONFIRMED
ss collect-dataset-items 42 --target-dataset-id 43 --items @refs-after-confirm.json
```

refs 文件是 `[ {"id":"sample_from_response","revision":4} ]`。每次编辑/状态变更后都须使用最新 revision；确认标注只改状态，收录才把样本加入目标 Golden。批量 1—100 条，无答案或已归档项先整理再收录。目标独立 ID，保留 sourceDatasetId/sourceItemId，源样本不变；重复收录跳过已有内容。已移除目标快照的恢复复用目标 ID 和标注。

## 人工 Golden 用例与历史 TRACE 人工样本

人工 `case.json`：`{"input":"人工设计问题","expectedOutput":"预期答案","metadata":{"tags":["边界"]},"status":"CONFIRMED"}`。

```bash
ss save-dataset-item 43 --spec @case.json
ss dataset-stats 43
ss dataset-items 42 --source MANUAL --full
```

人工新增仅对 GOLDEN/LEGACY 有效；CONFIRMED 需要答案。历史 TRACE 人工样本可以用原 ID/revision 编辑、确认、收录或归档，不自动搬迁、删除或改成 Trace 来源。需要整理时，先明确收录 Golden，再经用户确认是否归档源项。

所有写命令仍需 dry-run → 展示项目/源目标/样本引用 → 用户确认 → 同参数 `--yes`。HTTP 409/code 8106 表示类型禁止：向 TRACE 新增人工样本时改走真实 Trace 导入，或由用户选择 GOLDEN/LEGACY；向 GOLDEN 导入时先选候选集，再标注收录。不得自动更换目标或伪造来源。

## 旧回放保持

```bash
ss replay-runs --dataset-id 42
ss replay-create --dataset-id 42 --agent-version v2 --idempotency-key stable-key --source-run-id replay_from_response
ss replay-export replay_new_response --output ./frozen-inputs.json
```

旧 LEGACY 创建参数保持不变；sourceRunId 始终按历史冻结清单复用，包括当时的人工样本。`replay-export` 只导出执行输入和关联属性，不包含金标/metadata。不要为了满足新类型规则更改旧 ID、manifest 或导出数据；执行 Agent 仍需独立明确授权，见 [replay.md](replay.md)。

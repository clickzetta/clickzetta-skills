# 下载样本、本地 Agent 回放与比较

`ss` 为 `python3 <skill_dir>/scripts/singsight.py`，需要 Python 3.11+。项目配置和 Access Key 沿用 `ss config`，只读下载和查看结果无需额外确认。以下写命令先预览，用户授权后加 `--yes`。用户授权完整指定轮次的执行时，登记 attempt、执行、回报和 complete 作为一次流程执行。

## 1. 冻结本轮样本

```bash
ss dataset-items 42 --page 1 --page-size 100
ss replay-create --dataset-id 42 --agent-version v2 --idempotency-key regression-v2-001
# 确认上述内容后，完全相同的命令加 --yes。
```

`--item-ids sample_a,sample_b` 只选指定样本；省略表示全部。页面创建的轮次也可直接使用。返回的 `id` 是 `replay_...`。下一轮加 `--source-run-id <第一轮ID>` 复用原冻结样本，避免数据集编辑导致输入/金标发生变化。幂等键由调用方保存，同一请求重用同一键；改变参数应换键。

新增人工金标仅适用于 GOLDEN/LEGACY；TRACE 使用真实导入后按原 ID 标注，完整流程见 [数据集维护](datasets.md)。新增金标：`ss save-dataset-item 42 --spec @sample.json`，spec 示例：

```json
{"input":{"question":"怎样开电子发票？"},"expectedOutput":"在订单详情申请开票并填写抬头。"}
```

编辑使用 `--item-id`，spec 带当前 `revision`，防止覆盖并发编辑。原始 Trace 样本的 input 不能改，修改输入应新建样本。金标仅用于评分，不交给被测 Agent。

## 2. 完整下载到本地

```bash
ss replay-export <轮次ID> --output ./samples-v2.json
```

文件由全部分页组装，保留完整 JSON 输入；不受 CLI 默认 100 项/4000 字符摘要限制。格式：

```json
{
  "schemaVersion": 1,
  "baseUrl": "https://your-host/singsight",
  "run": {"id":"replay_example","datasetId":42,"agentVersion":"v2","plannedCount":1},
  "items": [{
    "id":"sample_example",
    "input":{"question":"怎样开电子发票？"},
    "traceAttributes":{
      "singsight_dataset_identifier":"sample_example",
      "singsight_replay_run_id":"replay_example"
    }
  }]
}
```

样本标识跨轮稳定，轮次 ID 每轮不同。新 Trace ID 每次执行新建。执行清单只含 input 和关联字段；金标、评估 metadata、Token 不在文件中。文件为 600 权限；目标路径存在时报错，不静默覆盖。

## 3. 接入自己的 Agent

准备 `my_agent.py`，实现 `run(input, trace_attributes)`，返回真实 Trace ID 或 `{"traceId": "..."}`。适配器通过 Python 模块搜索路径加载，可使用 `PYTHONPATH` 指定位置。以下为接入形状，`agent_client` 替换为已有调用客户端：

```python
def run(input, trace_attributes):
    result = agent_client.run(input=input, trace_attributes=trace_attributes)
    agent_client.flush_telemetry()
    return {"traceId": result.trace_id}
```

必须把 `trace_attributes` 写到实际 Agent 的根 Span 上：普通业务参数或 baggage 不会自动成为 Span 属性。跨进程调用时需由接收端入口 hook 写入。根 Span 结束并 flush 遥测后再返回；不要构造假的 Trace ID。adapter 不接收 gold、Token 或 attempt ID。

```bash
ss replay-execute --manifest ./samples-v2.json --adapter my_agent:run --journal ./run-v2.json
# 用户确认执行计划后：
ss replay-execute --manifest ./samples-v2.json --adapter my_agent:run --journal ./run-v2.json --yes
ss replay-status <轮次ID> --wait 120
```

预览不会导入 adapter 或执行样本。执行前校验服务地址、轮次状态和本地文件与服务端冻结内容一致，并检查历史 attempts。逐样本登记 attempt 后调用 adapter，成功回报新 Trace ID，异常回报 FAILED；单条失败仍继续其他样本。整批结束退出码 0，结果的 `failed` 可非零；这表示流程完成，不代表全部执行成功。批次结束后需等待采集入库，默认至少 30 秒收集窗口。

## 4. 中断与恢复

已有 journal 或已有 attempt 时禁止再次整批执行。journal 在 Agent 调用前记录 attempt ID、在回调前保存 outcome；回调失败立刻停止且不自动 retry。使用：

```bash
ss replay-attempts <轮次ID>
ss replay-attempt-finish <轮次ID> <attemptID> --status SUCCEEDED --trace-id <真实TraceID>
ss replay-complete <轮次ID>
```

检查 journal 的 `stage` 和服务端记录后补报，并加 `--yes`。同 attempt 同终态回报幂等；冲突回报被拒绝。若 stage 为 EXECUTING，先核对实际 Agent 任务及 Trace，不猜测执行结果。需要重新执行某个样本时，显式 `replay-attempt-create <轮次ID> --item-id <样本ID>`，用返回的 attempt 回报；样本/轮次属性保持原值。封存后不能再写执行结果。

## 5. 原始基线或两轮比较

```bash
# 原始 Trace 为基线（省略 baseline-run-id）
ss comparison-create --current-run-id <本轮ID> --evaluator-id 5
# 两轮回放比较
ss comparison-create --current-run-id <本轮ID> --baseline-run-id <第一轮ID> --evaluator-id 5 \
  --epsilon 0.01 --threshold 0.7 --score-min 0 --score-max 1
# 确认后加 --yes，然后查询：
ss comparison-status <比较ID> --wait 120
ss comparison-items <比较ID> --verdict REGRESSED
ss comparison-spans <比较ID> <样本ID> --side CURRENT
```

比较两侧使用同一冻结评估器及评分配置。`--evaluator-params @params.json` 遵循 Open API 的结构，例如 `{"prompts":{"question":"..."}}`。`--lower-is-better` 用于低分更好的指标。没有原始 Trace 的金标在原始基线比较时单列，但可跨回放轮次比较；失败、缺失、内容变更和评估失败不混入有效配对均分。

## API 与兼容性

所有路径前缀为 `/open/api/v1/eval`，Bearer JWT 来自项目 Access Key。

| 路径 | 方法 | 用途 |
|---|---|---|
| `/datasets/{id}/items` | GET / POST | 完整样本列表 / 新增金标 |
| `/datasets/{id}/items/{itemId}` | PUT | 带 revision 编辑 |
| `/replay-runs` | POST / GET | 创建轮次 / 按 datasetId 列表 |
| `/replay-runs/{id}` | GET | 状态和逐样本执行结果 |
| `/replay-runs/{id}/items` | GET | 原完整冻结记录，保留原协议 |
| `/replay-runs/{id}/execution-items` | GET | 新增执行专用分页投影，无 gold/metadata |
| `/replay-runs/{id}/attempts` | GET / POST | 新增分页查询执行记录 / 登记 attempt |
| `/replay-runs/{id}/attempts/{attemptId}` | PUT | 回报终态、traceId、errorMessage |
| `/replay-runs/{id}/complete`、`/reconcile` | POST | 批次结束 / 对账 |
| `/comparisons` | GET / POST | 比较列表 / 创建评估比较 |
| `/comparisons/{id}`、`/items`、`/items/{itemId}/spans` | GET | 汇总、分页行和冻结 Span |

分页采用 `page`（从 1 开始）、`pageSize`（最大 200），响应 `items/total/page/pageSize`。GET 不改冻结内容。POST attempts 新增可选 `onlyIfNotStarted:true`，若该样本曾登记过 attempt 则拒绝，用于防止批量执行器并发/重复启动；旧请求不带该字段时，显式重试行为不变。旧数据集、Trace 导入与固定 Trace 评估命令保持原协议。

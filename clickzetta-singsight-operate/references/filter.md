# 评估 filter

`ss preview`、`ss trigger-eval`、`ss filter-options` 的 `--filter` 是同一个 JSON 对象。评估线上 Trace 时用 filter；评估数据集时改用 `--dataset-id`，两者只能二选一。同一个 filter 先 `preview` 再 `trigger-eval`，两者语义完全一致。

## 字段

| 字段 | 类型 | 含义 |
|---|---|---|
| `time_start`, `time_end` | 带时区的 UTC ISO 8601 字符串 | `event_time` 范围（闭区间），preview/trigger-eval 必填，`time_start` 必须早于 `time_end` |
| `date_range_days` | 非负整数 | 最近 N 天（`event_date >= CURRENT_DATE - N`） |
| `has_error` | 布尔 | `true`：包含错误 span；`false`：不包含错误 span |
| `min_duration_ms` | 非负数 | span 耗时下限 |
| `service_name`, `agent_name`, `model_name`, `model_provider`, `platform`, `tool_name`, `span_name`, `span_kind`, `ai_span_kind`, `event_type`, `agent_source`, `operation_name`, `status_code`, `error_type`, `user_id`, `session_id`, `trace_id` | 值数组，或 `{"none_of": [...]}` | 数组：取值在其中；`none_of`：取值不在其中（含空值）。1-100 个标量值 |
| `raw_span_attributes` | 对象 `{属性名: 值}` | `raw_span_attributes[属性名] = 值`，多个键为 AND |
| `tool_call_args` | 对象 `{JSON 路径: 值}` | 工具调用参数 `$.路径 = 值`，多个键为 AND |

不在上表中的字段会被拒绝。`operation_name` 常为空，识别具体操作优先用 `span_name`。候选值用 `ss filter-options --filter '{"time_start":...,"time_end":...}'` 获取，每个维度最多返回 100 个非空值。

## 粒度（`--granularity`）

- `TRACE`（默认）：span 级条件表示“该 Trace 中存在满足条件的 span”；`none_of` 和 `has_error: false` 表示“该 Trace 中不存在满足条件的 span”。
- `SESSION`：同上，按 `session_id` 聚合。
- `SPAN`：条件直接作用在每个 span 上。

## 示例

最近一天 workweave 服务中出错的 Trace：

```json
{
  "time_start": "2026-11-19T00:00:00Z",
  "time_end": "2026-11-20T00:00:00Z",
  "service_name": ["workweave"],
  "has_error": true
}
```

调用过飞书工具、但没有用 `gpt-4o` 的 Trace：

```json
{
  "time_start": "2026-11-13T00:00:00Z",
  "time_end": "2026-11-20T00:00:00Z",
  "tool_name": ["feishu_get_message", "feishu_search_chats"],
  "model_name": {"none_of": ["gpt-4o"]}
}
```

较长的 filter 先写入文件，再用 `--filter @filter.json` 传入，preview 和 trigger-eval 复用同一个文件。

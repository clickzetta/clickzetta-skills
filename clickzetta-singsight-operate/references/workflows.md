# 常见流程

`ss` = `python3 <skill_dir>/scripts/singsight.py`。时间均为 UTC。

## 1. Trace 排障

1. `ss schema-context` 确认 schema（下例为 `public`）和可用字段。
2. 定位失败 Trace（必须带 `event_time` 范围）：

   ```bash
   ss sql "SELECT trace_id, MIN(event_time) AS start_time, COUNT(*) AS spans,
             SUM(CASE WHEN is_error THEN 1 ELSE 0 END) AS error_spans
           FROM public.ai_agent_trace_detail
           WHERE event_time >= TIMESTAMP '2026-11-19 00:00:00' AND event_time < TIMESTAMP '2026-11-20 00:00:00'
           GROUP BY trace_id HAVING SUM(CASE WHEN is_error THEN 1 ELSE 0 END) > 0
           ORDER BY start_time DESC LIMIT 20"
   ```

3. 取出单个 Trace 的全部 Span，用 `parent_span_id` 重建因果链：

   ```bash
   ss sql "SELECT span_id, parent_span_id, event_time, service_name, span_name, operation_name,
             event_type, status_code, error_type, status_message, duration_ms
           FROM public.ai_agent_trace_detail
           WHERE event_time >= TIMESTAMP '2026-11-19 00:00:00' AND event_time < TIMESTAMP '2026-11-20 00:00:00'
             AND trace_id = '<trace_id>'
           ORDER BY event_time LIMIT 100"
   ```

4. 结论中给出 user-facing root Span（`parent_span_id` 为空）、它的直接子 Span、最底层失败 Span 的 `span_name`，以及 `error_type` / `status_message`。不要只报告 `service_name`。
5. 延迟分析用 P95（`percentile_approx(duration_ms, 0.95)`），不要只看平均值。用户运营指标（DAU、留存）查 `ai_agent_user_daily`。

## 2. 线上评估

1. 写 filter 文件 `f.json`（字段见 [filter.md](filter.md)），用 `ss filter-options --filter @f.json` 确认候选值拼写。
2. `ss preview --filter @f.json`：确认 `totalTraces` / `sampledTraces`。样本太多时缩小时间范围或加 `--sampling-rate 0.2`（trigger-eval 时用同一个值）。
3. 选评估器：`ss evaluators`（结果较大，配合 `--full` 用 `jq '.items[] | {id, name, evaluatorGroup, scoreType}'` 浏览）。
   需要新评估器时写 spec 文件：

   ```json
   {
     "name": "Feishu Answer Grounding",
     "evaluator_group": "Agent Execution",
     "description": "回答是否基于飞书工具返回的内容",
     "evaluator_config": {"step_prompts": [
       {"step": "extract", "prompt": "从 trace 中提取用户问题、工具返回和最终回答……"},
       {"step": "generate_verdict", "prompt": "根据提取结果判断……只返回 JSON {\"score\": 0-1, \"reason\": \"...\"}"}
     ]},
     "score_type": "NUMERIC", "score_min": 0, "score_max": 1
   }
   ```

   `ss create-evaluator --spec @e.json` 查看 dry run，用户确认后加 `--yes`，记下返回的 `id`。

   确定性规则（只看工具名、命令文本、调用次数和先后）可以写成 SQL 步骤：`{"step": "...", "type": "SQL", "prompt": "<规则原文>", "sql": "<脚本>"}`。脚本是注释头加一条 `INSERT INTO ai_agent_eval_detail (...) ... ;`，只能读 `{{system:scope}}` 和带 `{{system:span_time_start}}` / `{{system:span_time_end}}` 边界的 `ai_agent_trace_detail`；中间步骤的 score 写 0、success 写 NULL，最后一步的 success 不能为 NULL。服务端保存时会静态校验，含 SQL 步骤的评估器只能用于 TRACE 粒度、评估线上 Trace 的任务。完整契约见仓库 `doc/design/EVAL_SQL_STEP.md`；先在评估器编辑页“校验并试跑”通过再保存。
4. `ss trigger-eval --name "<名称>" --evaluator-id <id> --filter @f.json` 查看 dry run（会消耗评估配额），用户确认后加 `--yes`，记下返回的 job `id`。
5. `ss eval-status <job> --wait 600`：状态到 `COMPLETE`、`ERROR` 或 `STOPPED` 后返回；超时会带 `wait_timed_out: true`，可以再次等待。
6. `ss eval-results <job> --page-size 20`：查看分数和理由；只看低分用 `--max-score 0.5`。需要原始对话时按 `traceId` 回到流程 1 查 Span。

## 3. 数据集回归

这里评估已有 Trace 的静态快照，适合调试评估器。要执行新版 Agent 并比较新旧输出，使用[本地回放与轮次比较](replay.md)。

1. `ss datasets` 查看已有数据集；新建用 `ss create-dataset --name "<名称>" [--tag <tag>]`（dry run → 确认 → `--yes`）。`datasetTag` 创建后不可修改。
2. 加入 Trace，优先按评估任务：

   ```bash
   # 某次线上评估中的低分样本
   ss add-traces <dataset_id> --eval-job-id <job> --max-score 0.5
   # 该评估任务 filter 命中的全部 Trace
   ss add-traces <dataset_id> --eval-job-id <job> --job-scope FILTER
   # 少量手工挑选（最多 100 条）
   ss add-traces <dataset_id> --trace-ids <id1>,<id2> --time-start 2026-11-19T00:00:00Z --time-end 2026-11-20T00:00:00Z
   ```

   每条都先看 dry run，确认后加 `--yes`。来源评估任务必须是线上 Trace 评估，不能是数据集评估。已在数据集中的 Trace 会自动跳过，重试安全。
3. `ss import-status <import_id> --wait 300`：等到 `SUCCEEDED`（看 `addedTraces` / `addedSpans`）或 `FAILED`。
4. 查看数据集内容（分区键 `dataset_tag`，不需要时间范围）：

   ```bash
   ss sql "SELECT trace_id, MIN(event_time) AS start_time, COUNT(*) AS spans
           FROM public.ai_agent_eval_dataset_detail WHERE dataset_tag = '<datasetTag>'
           GROUP BY trace_id ORDER BY start_time LIMIT 100"
   ```

5. `ss preview --dataset-id <id>`，再 `ss trigger-eval --name "<名称>" --evaluator-id <id> --dataset-id <id>`（dry run → 确认 → `--yes`）。
6. 用 `ss eval-results` 对比同一数据集上不同评估任务的分数，按 `traceId` 逐条比较变化。

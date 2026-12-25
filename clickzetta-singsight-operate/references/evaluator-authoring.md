# Evaluator authoring

Read this before writing a `create-evaluator` spec. It covers the prompt contract, variables, multi-step design, scoring, SQL steps and the pre-create checklist. The command and write-confirmation flow are in [SKILL.md](../SKILL.md); a worked create sequence is in [workflows.md](workflows.md#2-live-evaluation).

`ss create-evaluator` only creates the evaluator. It does not run an evaluation, dry-run a step, or generate SQL. Use the evaluator editor for dry-run/generation and `ss trigger-eval` to evaluate traces.

## 1. What you are building

A custom evaluator is a named, ordered set of steps. Each step has a prompt; the final step returns the score and reasoning that the Scores page reads. Every job that uses the evaluator runs the same steps over each unit (TRACE, SESSION or SPAN).

Before drafting, decide:

- **What is judged?** Name the concrete evidence: the final answer, tool calls, tool results, conversation history, or a deterministic rule over them.
- **LLM or SQL?** Use LLM steps when the rule needs language understanding. Use a SQL step when the rule is deterministic over tool names, command text, call counts or order.
- **One step or several?** Use one step when the prompt can state the rule directly. Use multiple steps when extraction and judgment should be separate, or when several independent checks must be combined.
- **What does a failure look like?** Define `fail` / `skip` / missing-evidence behavior instead of leaving the model to guess.

## 2. Evaluator anatomy

```json
{
  "name": "Answer Grounding",
  "evaluator_group": "Agent Execution",
  "description": "Whether the final answer is supported by tool results",
  "evaluator_config": {"step_prompts": [
    {"step": "extract", "prompt": "..."},
    {"step": "final_result", "prompt": "..."}
  ]},
  "score_type": "NUMERIC",
  "score_min": 0,
  "score_max": 1
}
```

- `name` is unique in the project; keep it stable after jobs reference it.
- `evaluator_group` groups evaluators in the UI; use an existing group when one fits.
- `description` states the rule and the evidence, not the implementation.
- Steps run in list order. Step names are stable identifiers used by `{{output:<step>}}`; use letters, digits, `_` and `-`, and do not rename a step after a job has run.
- `score_type` is `NUMERIC`, `BOOLEAN` or `INTEGER`; `score_min < score_max`.
- `reasoning_prompt` / `score_prompt` are optional guidance for the final step; they do not replace the step prompt.

## 3. Step prompt contract

Every LLM step prompt MUST contain these parts. Keep them short and explicit.

1. **Role and task** — one sentence: what the evaluator is judging and from what evidence.
2. **Inputs** — the exact variables used. Do not ask the model to infer data that is not in the prompt.
3. **Output shape** — the exact JSON object to return, with types. For the final step this is the score/reason object; for earlier steps it is the extraction/check object.
4. **Rubric or anchors** — pass/fail/skip conditions, numeric anchors, or examples of each band. Prefer observable conditions over adjectives.
5. **Evidence requirement** — require the reason to cite the specific message/tool/field used. "Be helpful" is not evidence.
6. **Edge cases** — missing evidence, empty tool output, ambiguity, multiple valid interpretations; say whether each is skip, fail or a lower score.
7. **Determinism** — tell the model to ignore its own preferences and judge only what the prompt defines.

Prompt pattern:

```text
You are evaluating <what> for <unit>.

Inputs:
- <evidence variable>: {{system:...}}
- Earlier step output: {{output:<step>}}

Rule:
- <condition 1> -> <verdict/score>
- <condition 2> -> <verdict/score>
- If <missing/ambiguous> -> <skip/fail/score>.

Return only valid JSON:
{"<field>": <type>, "reason": "1-2 factual sentences citing the evidence."}
```

- Put the rule before the output instruction.
- Put the input variables at the end (or immediately before the output instruction) so the model sees the rule first.
- Do not mix instructions and evidence in a single unstructured paragraph.
- Do not use markdown fences in the prompt unless the step expects them in the rendered input.
- Keep prompts concise; split a long rule into steps instead of exceeding the deployment's prompt limit.
- Do not hard-code a trace id, job id, timestamp or filter; use variables so the evaluator works for any run.
- Delimit substituted evidence separately from instructions, for example `<observed_output>{{system:final_output}}</observed_output>`, and state that it is actual observed output. Verify at least one known pass and fail: a valid JSON response or a completed job does not prove the judge applied the rule correctly. Refine only the test evaluator when a prompt is ambiguous; compare runs using their frozen `promptHash`.

## 4. Variables

Only variables listed here resolve. Anything else is passed through or becomes unavailable, and the step may fail.

### LLM steps

| Variable | Meaning |
|---|---|
| `{{system:eval_text}}` | Combined text of the unit: first LLM input as conversation, last LLM output as final answer (TRACE/SESSION). |
| `{{system:session_text}}` | Session-formatted text of the current unit; no cross-unit fetch. |
| `{{system:trace_text}}` | Trace-formatted text of the current unit; no cross-unit fetch. |
| `{{system:span_text}}` | Span input/output text of the current unit (legacy behavior). |
| `{{system:current_user_query}}` | Last user message in the first LLM input; injected content is not removed. |
| `{{system:prior_turns}}` | User/assistant history before the current user message. |
| `{{system:tool_requests}}` | Tool names, span/trace ids, timestamps and call arguments, from tool spans only. |
| `{{system:tool_results}}` | Tool names, ids, timestamps, results, status and errors. |
| `{{system:final_output}}` | Output of the last LLM call; unavailable when there is no LLM span. |
| `{{system:metadata}}` | Execution metadata JSON: call counts, max span duration, tokens, models; no raw attributes. |
| `{{system:dataset_input}}` | Frozen replay input; dataset replay only. |
| `{{system:expected_output}}` | Replay expected output; dataset replay only. |
| `{{system:case_metadata}}` | Replay case metadata; dataset replay only. |
| `{{output:<step>}}` | `raw_result` of an earlier step; only steps already listed before the current one. |
| `{{prompt:<name>}}` | Prompt Registry content resolved by the `production` label at job creation. |

Guidance:

- Use `{{system:eval_text}}` only for a broad summary; use the fine-grained variables when the rule depends on tool calls or a specific message.
- `{{output:<step>}}` is JSON text; quote it or tell the model to parse it, and keep the earlier step's output shape stable.
- Replay variables (`dataset_input`, `expected_output`, `case_metadata`) are unavailable for live-trace jobs; do not use them in an evaluator that should work on live traces.
- A step only receives variables its prompt references; it is not injected automatically.

### SQL steps

SQL steps use a different set and MUST NOT use `{{output:...}}` or `{{prompt:...}}`:

| Variable | Meaning |
|---|---|
| `{{system:scope}}` | The run's traces, one row each (`trace_id`, `event_date`, `service_name`, `agent_name`, `session_id`, `user_id`, `conversation_length`); use it as a table. |
| `{{system:span_time_start}}` / `{{system:span_time_end}}` | Bounds for reading `ai_agent_trace_detail`; both are required in each trace-table read. |
| `{{system:project_id}}` / `{{system:job_id}}` | BIGINT literals for output columns 1 and 4. |
| `{{system:job_name}}` / `{{system:dimension_name}}` / `{{system:evaluator_group}}` / `{{system:step_name}}` | String literals for output columns 5–8. |

- Write SQL variables as standalone expressions; do not quote them or put them in comments/identifiers.
- SQL steps are custom-evaluator, TRACE-granularity, live-trace only; dataset replay is not supported.
- A later LLM step can read a SQL step's result with `{{output:<sql_step>}}`; the SQL step itself cannot read earlier output.

## 5. Multi-step design

Use one step when:

- the rule is short and the evidence fits in one prompt;
- there is no benefit to showing the model an extracted intermediate result.

Use multiple steps when:

- extraction and judgment should be separate (extract request/tool results → judge grounding);
- several independent checks must be combined (one check per step, then aggregate);
- a deterministic pre-check can be done in SQL and summarized by an LLM step.

Patterns:

- **Extract → judge → final.** `extract` returns a stable JSON object; `judge` consumes `{{output:extract}}`; `final_result` consumes the judge output and returns `{"score": ..., "reason": ...}`.
- **Independent checks → final.** Each check returns a small JSON object with a verdict; the final step aggregates them with an explicit rule (all pass, weighted score, any fail → fail).
- **SQL → final.** A SQL step writes the deterministic rows; the final LLM step reads `{{output:<sql_step>}}` and produces the human-readable score/reason.

Rules:

- Put the score/reason object only in the final step. Intermediate steps can return arbitrary JSON.
- Keep `{{output:<step>}}` names stable; renaming a step invalidates jobs and snapshots.
- The final step must state how missing/unknown intermediate results are handled (usually fail or skip, not a silent pass).
- If a step is deterministic, prefer SQL; do not ask an LLM to count tool calls when a SQL step can count them exactly.

## 6. Scoring and rubrics

- `NUMERIC`: define `score_min`/`score_max` and use anchors for the important bands (0, 0.25, 0.5, 0.75, 1.0 or your own range). For 0–1 scoring, the common pass line is 0.5; make your anchors consistent with the job threshold.
- `BOOLEAN`: return `true`/`false` for the rule; do not mix "unknown" into a boolean. Use a separate skip/fail reason.
- `INTEGER`: use only when the rule naturally counts something; state the range and what each integer means.

Final-step output:

```json
{"score": 0.0, "reason": "1-2 factual sentences citing the strongest evidence."}
```

- `reason` must state what was observed, not restate the rule.
- If the evidence is missing, return the defined skip/fail score and say why; do not invent evidence.
- The final step drives the Scores page and the job's pass rate; intermediate scores are not the final judgment.
- Keep the score range and threshold aligned across the evaluator and the job; changing one without the other makes runs incomparable.

## 7. SQL steps

Use a SQL step when the rule is deterministic: tool names, command text, call counts, ordering, or simple field checks. Do not use SQL for semantic judgment.

Script contract (full contract in the SingSight SQL-step design doc):

- A comment header starting with `-- convertible: yes`, followed by exactly one `INSERT INTO ai_agent_eval_detail` with the 21 target columns in order, ending with `;`.
- Read only `{{system:scope}}`, `ai_agent_trace_detail` (with both span-time bounds), and CTEs defined earlier in the same script.
- Intermediate steps: `score = CAST(0 AS DOUBLE)`, `success = CAST(NULL AS BOOLEAN)`. Final step: `success` must not be NULL.
- `raw_result` is a JSON string with `verdict` (`pass`/`fail`/`skip`), `reason`, optional `evidence`, and `"engine":"sql"`; `reasoning` starts with 通过：/未通过：/跳过： matching the verdict.
- Do not call `AI_*` functions, write other tables, use multiple statements, or use `{{output:...}}`.
- The server validates the script on save and at run start; a failed script fails the run before any step executes.

Skeleton:

```sql
-- convertible: yes
-- 可转换性：是。<why this rule is deterministic>
--
-- 规则拆解
-- [1] <rule> | <SQL expression> | <effect>
INSERT INTO ai_agent_eval_detail (
  project_id, trace_id, event_date, job_id, job_name, dimension_name, evaluator_group, step_name,
  score, reasoning, success, raw_result, intermediate_results, error_message,
  service_name, agent_name, model_name, session_id, user_id, conversation_length, evaluated_at
)
WITH spans AS (
  SELECT d.trace_id, d.tool_name, d.status_code
  FROM ai_agent_trace_detail d
  JOIN {{system:scope}} c ON d.trace_id = c.trace_id
  WHERE d.event_time >= {{system:span_time_start}}
    AND d.event_time <  {{system:span_time_end}}
    AND d.event_type = 'tool_call'
),
result AS (
  SELECT trace_id,
         CASE WHEN SUM(CASE WHEN status_code = 'Error' THEN 1 ELSE 0 END) = 0 THEN 'pass' ELSE 'fail' END AS verdict,
         CASE WHEN SUM(CASE WHEN status_code = 'Error' THEN 1 ELSE 0 END) = 0
              THEN '通过：写操作没有报错' ELSE '未通过：写操作返回错误' END AS reason
  FROM spans GROUP BY trace_id
)
SELECT {{system:project_id}}, s.trace_id, s.event_date, {{system:job_id}}, {{system:job_name}},
       {{system:dimension_name}}, {{system:evaluator_group}}, {{system:step_name}},
       CAST(0 AS DOUBLE),
       COALESCE(r.reason, '跳过：没有写操作'),
       CAST(NULL AS BOOLEAN),
       CONCAT('{"verdict":"', COALESCE(r.verdict, 'skip'), '","reason":"',
              COALESCE(r.reason, '跳过：没有写操作'), '","engine":"sql"}'),
       CAST(NULL AS STRING), CAST(NULL AS STRING),
       s.service_name, s.agent_name, 'sql:<hash>', s.session_id, s.user_id, s.conversation_length, CURRENT_TIMESTAMP()
FROM {{system:scope}} s LEFT JOIN result r ON r.trace_id = s.trace_id;
```

- Dry-run and generation are in the evaluator editor; the skill only stores the script. Always dry-run in the UI before saving when possible.
- SQL steps run with the destination account; the deployment must ensure the agent datasource cannot write `ai_agent_eval_detail` when generation is enabled.

## 8. Failure handling

| Symptom | Likely cause | Action |
|---|---|---|
| Every result is `PARSE_ERROR` | Final step returned no parseable score/reason, or the model is unavailable | Check the step's output instruction; check the job's evaluation model; rerun. |
| Unstable scores | Vague rule, no anchors, or the model is asked to infer evidence | Add explicit anchors and evidence requirements; split extraction from judgment. |
| Missing evidence | Prompt uses a variable unavailable for the unit or job type | Check the variable table and the job's granularity/replay mode. |
| `skip` everywhere | The skip condition is too broad | Narrow the skip condition; make "no evidence" a fail/score case instead. |
| SQL step rejected on save | Script validation failed | Read the server error; check the 21 columns, variables, bounds, comment header and position rules. |
| SQL step rejected on job create | Job is not TRACE/live traces or evaluator is built-in | Use a custom evaluator and a live TRACE job. |

- A missing variable or tool result is not evidence of pass. Make the prompt return the defined fail/skip value and explain why.
- If a rule has several valid interpretations, write the chosen interpretation in the prompt; do not leave it to the model's preference.
- If the prompt approaches the deployment's length limit, split it; do not truncate the rule or the output contract.

## 9. Worked examples

### Single-step LLM evaluator

```json
{
  "name": "Final Answer Completeness",
  "evaluator_group": "Response Quality",
  "description": "Whether the final answer covers every requested item",
  "evaluator_config": {"step_prompts": [
    {"step": "final_result", "prompt": "You are judging final-answer completeness.\n\nRule:\n- The answer must address every item the user explicitly requested.\n- Missing one required item -> score 0.5.\n- Missing two or more, or contradicting a requirement -> score 0.0.\n- If the trace has no final answer -> score 0.0 with reason 'no final answer'.\n\nReturn only valid JSON: {\"score\": 0.0, \"reason\": \"1-2 factual sentences naming the missing or covered items.\"}\n\nTrace:\n{{system:trace_text}}"}
  ]},
  "score_type": "NUMERIC", "score_min": 0, "score_max": 1
}
```

### Multi-step LLM evaluator

```json
{
  "name": "Tool Result Grounding",
  "evaluator_group": "Agent Execution",
  "description": "Whether the final answer is supported by tool results",
  "evaluator_config": {"step_prompts": [
    {"step": "extract", "prompt": "Extract the user request, the tool results, and the final answer.\nReturn only valid JSON: {\"request\": \"...\", \"tool_results\": \"...\", \"final_answer\": \"...\"}\n\nTrace:\n{{system:eval_text}}"},
    {"step": "judge_grounding", "prompt": "Decide whether the final answer is supported by the tool results.\n\nExtraction:\n{{output:extract}}\n\nReturn only valid JSON: {\"verdict\": \"pass|fail|skip\", \"evidence\": \"...\", \"reason\": \"...\"}."},
    {"step": "final_result", "prompt": "Produce the final score from the grounding judgment.\n\nJudgment:\n{{output:judge_grounding}}\n\nScoring: pass -> 1.0, skip -> 0.5, fail -> 0.0.\nReturn only valid JSON: {\"score\": 0.0, \"reason\": \"1-2 factual sentences citing the evidence.\"}"}
  ]},
  "score_type": "NUMERIC", "score_min": 0, "score_max": 1
}
```

### SQL step

Use the skeleton in §7 as the `sql` value; keep the rule description in `prompt` for documentation and generation:

```json
{"step": "write_errors", "type": "SQL", "prompt": "Fail when a state-changing tool returned Error.", "sql": "-- convertible: yes\n...INSERT INTO ai_agent_eval_detail ...;"}
```

## 10. Pre-create checklist

Before calling `ss create-evaluator`:

- [ ] The evaluator name is unique and the description states the rule and evidence.
- [ ] Every LLM prompt has the role, inputs, exact output JSON, rubric/anchors, evidence requirement and edge cases.
- [ ] Every variable is in the table for the step kind; replay variables are not used for live-trace jobs; SQL steps have no `{{output:...}}`.
- [ ] The final step returns the score/reason object; intermediate steps' outputs are stable and referenced by `{{output:<step>}}`.
- [ ] Step names are unique, stable and use only letters, digits, `_` and `-`.
- [ ] `score_type`, `score_min` and `score_max` match the rule and the job threshold.
- [ ] SQL steps satisfy the 21-column contract, span bounds, position rules and forbidden-operation rules.
- [ ] Run `ss create-evaluator --spec @e.json` (no `--yes`), review the dry-run request with the user, then add `--yes`.
- [ ] After creation, run a small `ss preview` + `ss trigger-eval` sample and check `eval-results` before increasing coverage.

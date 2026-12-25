"""Additive dataset replay commands. Kept separate from the legacy CLI workflows."""

import contextlib
import copy
import importlib
import json
import math
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

PREFIX = "/open/api/v1/eval"
COMMANDS = {
    "dataset-defaults", "dataset-stats", "dataset-item-status", "collect-dataset-items", "dataset-trace-spans",
    "dataset-items", "save-dataset-item", "replay-create", "replay-runs", "replay-status",
    "replay-items", "replay-export", "replay-execute", "replay-attempts",
    "replay-attempt-create", "replay-attempt-finish", "replay-complete", "replay-reconcile",
    "comparison-create", "comparisons", "comparison-status", "comparison-items", "comparison-spans",
}
TERMINAL_RUN = {"SEALED", "ERROR"}
TERMINAL_COMPARISON = {"COMPLETE", "ERROR"}
OUTCOMES = ("SUCCEEDED", "FAILED", "TIMED_OUT", "CANCELLED")
VERDICTS = ("IMPROVED", "UNCHANGED", "REGRESSED", "UNPAIRED", "CONTENT_CHANGED", "EVAL_PENDING", "EVAL_FAILED")


def register(add, paging, confirm, waiting, json_arg, positive_int, ids_arg):
    p = add("dataset-defaults", "initialize project default Golden/Trace collections (write)"); confirm(p)
    p = add("dataset-stats", "current sample counts by annotation status"); p.add_argument("dataset_id", type=positive_int)
    p = add("dataset-trace-spans", "read original trace evidence for annotation")
    p.add_argument("dataset_id", type=positive_int); p.add_argument("trace_id")
    p = add("dataset-item-status", "confirm annotations, archive or restore selected samples (write)")
    p.add_argument("dataset_id", type=positive_int); p.add_argument("--items", type=json_arg, required=True, help="JSON array of {id, revision}, 1..100")
    p.add_argument("--status", choices=("DRAFT", "CONFIRMED", "ARCHIVED"), required=True); confirm(p)
    p = add("collect-dataset-items", "collect annotated samples into another Golden Set (write)")
    p.add_argument("dataset_id", type=positive_int); p.add_argument("--target-dataset-id", type=positive_int, required=True)
    p.add_argument("--items", type=json_arg, required=True, help="JSON array of {id, revision}, 1..100"); confirm(p)
    p = add("dataset-items", "list structured samples (including gold) without changing legacy trace APIs")
    p.add_argument("dataset_id", type=positive_int); paging(p, 100)
    p.add_argument("--query"); p.add_argument("--status", choices=("LEGACY", "DRAFT", "CONFIRMED", "ARCHIVED"))
    p.add_argument("--source", choices=("TRACE", "MANUAL"))
    p = add("save-dataset-item", "create a GOLDEN/LEGACY manual case or edit any existing sample with its revision (write)")
    p.add_argument("dataset_id", type=positive_int); p.add_argument("--item-id")
    p.add_argument("--spec", type=json_arg, required=True); confirm(p)
    p = add("replay-create", "freeze selected samples for an Agent version (write)")
    p.add_argument("--dataset-id", type=positive_int, required=True)
    p.add_argument("--agent-version", required=True)
    p.add_argument("--idempotency-key", required=True, help="reuse the same key for the same creation request")
    p.add_argument("--source-run-id"); p.add_argument("--item-ids", type=ids_arg)
    p.add_argument("--timeout-seconds", type=positive_int, default=3600); confirm(p)
    for name in ("replay-runs", "comparisons"):
        p = add(name, "list runs or comparisons for a dataset")
        p.add_argument("--dataset-id", type=positive_int, required=True)
    for name in ("replay-status", "comparison-status"):
        p = add(name, "inspect status, optionally wait for completion")
        p.add_argument("id"); waiting(p)
    for name in ("replay-items", "replay-attempts", "comparison-items"):
        p = add(name, "list execution inputs, attempts, or paired scores")
        p.add_argument("id"); paging(p, 100)
        if name == "comparison-items": p.add_argument("--verdict", choices=VERDICTS)
    p = add("replay-export", "download ALL frozen execution inputs to a private local JSON file")
    p.add_argument("id"); p.add_argument("--output", required=True)
    p = add("replay-execute", "execute an exported manifest with a local Agent adapter (write)")
    p.add_argument("--manifest", required=True); p.add_argument("--adapter", required=True)
    p.add_argument("--journal", required=True, help="new private journal; existing files are never rerun")
    confirm(p)
    p = add("replay-attempt-create", "register an execution attempt; retries must be explicit (write)")
    p.add_argument("id"); p.add_argument("--item-id", required=True); confirm(p)
    p = add("replay-attempt-finish", "report an existing attempt result without executing the Agent (write)")
    p.add_argument("id"); p.add_argument("attempt_id")
    p.add_argument("--status", choices=OUTCOMES, required=True)
    p.add_argument("--trace-id"); p.add_argument("--error-message"); confirm(p)
    for name in ("replay-complete", "replay-reconcile"):
        p = add(name, "finish execution or reconcile traces (write)"); p.add_argument("id"); confirm(p)
    p = add("comparison-create", "evaluate two sides with the same frozen scoring config (write)")
    p.add_argument("--current-run-id", required=True); p.add_argument("--baseline-run-id")
    p.add_argument("--evaluator-id", type=positive_int, required=True)
    p.add_argument("--evaluator-params", type=json_arg)
    p.add_argument("--epsilon", type=float, default=0.01)
    p.add_argument("--threshold", type=float, default=0.5)
    p.add_argument("--score-min", type=float, default=0)
    p.add_argument("--score-max", type=float, default=1)
    p.add_argument("--lower-is-better", action="store_true"); confirm(p)
    p = add("comparison-spans", "inspect one sample's frozen baseline or current spans")
    p.add_argument("id"); p.add_argument("item_id"); p.add_argument("--side", choices=("BASELINE", "CURRENT"), required=True)


def _part(value):
    return quote(str(value), safe="")


def _attributes(item_id, run_id):
    return {"singsight_dataset_identifier": item_id, "singsight_replay_run_id": run_id}


def _write_json(path, data, exclusive=False):
    """Atomic private output; never chmod an existing user-owned parent directory."""
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if exclusive:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream: stream.write(text)
    else:
        fd, name = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream: stream.write(text)
            os.replace(name, path)
        finally:
            if os.path.exists(name): os.unlink(name)
    return str(path.resolve())


def dispatch(client, args, *, out, dry_run, invalid, error):
    cmd = args.command

    def request(method, path, **kwargs):
        try:
            return client.request(method, PREFIX + path, **kwargs)
        except error as exc:
            if str(exc.code) == "8106":
                exc.retryable = False
                exc.next_action = "Use TRACE/LEGACY for real Trace imports and GOLDEN/LEGACY for new manual cases; edit existing samples with --item-id and revision, then collect-dataset-items to promote. Do not change the target automatically."
                raise
            if method != "GET":
                exc.retryable = False
                exc.next_action = "Inspect the run/attempt or comparison before any retry; the request may have been accepted."
            raise

    def write(method, path, body=None):
        if not args.yes:
            dry_run(method, PREFIX + path, body)
            return 0
        return out(request(method, path, body=body))

    def all_pages(path):
        items, page, total = [], 1, None
        while True:
            data = request("GET", path, params={"page": page, "pageSize": 200})
            if (not isinstance(data, dict) or not isinstance(data.get("items"), list)
                    or not isinstance(data.get("total"), int) or not isinstance(data.get("pageSize"), int)
                    or data["pageSize"] < 1 or data.get("page") != page):
                raise error("Invalid paginated replay response.", code="UPSTREAM_INVALID_RESPONSE")
            if total is not None and total != data["total"]:
                raise error("Replay collection changed while downloading; download it again.", code="REPLAY_CHANGED")
            total = data["total"]
            items.extend(data["items"])
            if len(items) >= total:
                if len(items) != total: raise error("Replay count mismatch.", code="UPSTREAM_INVALID_RESPONSE")
                return items
            if not data["items"]: raise error("Replay page is incomplete.", code="UPSTREAM_INVALID_RESPONSE")
            page += 1

    def poll(path, terminal):
        deadline = time.monotonic() + max(0, args.wait)
        while True:
            data = request("GET", path)
            if args.wait <= 0 or data.get("status") in terminal: return out(data)
            if time.monotonic() >= deadline: return out({**data, "wait_timed_out": True})
            time.sleep(min(args.interval, max(0, deadline - time.monotonic())))

    try:
        if cmd == "dataset-defaults":
            return write("POST", "/datasets/defaults")
        if cmd == "dataset-stats":
            return out(request("GET", f"/datasets/{args.dataset_id}/items/stats"))
        if cmd == "dataset-trace-spans":
            if not re.fullmatch(r"[0-9a-fA-F]{16,64}", args.trace_id): raise invalid("Expected a real 16..64 digit Trace ID.")
            return out(request("GET", f"/datasets/{args.dataset_id}/traces/{_part(args.trace_id)}/spans"))
        if cmd in ("dataset-item-status", "collect-dataset-items"):
            refs = args.items
            if not isinstance(refs, list) or not 1 <= len(refs) <= 100:
                raise invalid("--items must be a JSON array of 1..100 {id, revision} references.")
            for ref in refs:
                if (not isinstance(ref, dict) or set(ref) != {"id", "revision"} or not isinstance(ref["id"], str)
                        or not ref["id"].strip() or type(ref["revision"]) is not int or ref["revision"] < 1):
                    raise invalid("Each selected sample needs a nonempty id and current positive revision.")
            if len({ref["id"] for ref in refs}) != len(refs): raise invalid("Selected sample IDs must be unique.")
            if cmd == "dataset-item-status":
                return write("POST", f"/datasets/{args.dataset_id}/items/status", {"items": refs, "status": args.status})
            if args.target_dataset_id == args.dataset_id: raise invalid("Choose another Golden Set as target.")
            return write("POST", f"/datasets/{args.dataset_id}/items/collect", {"items": refs, "targetDatasetId": args.target_dataset_id})
        if cmd == "dataset-items":
            return out(request("GET", f"/datasets/{args.dataset_id}/items", params={"page": args.page, "pageSize": args.page_size,
                       "query": args.query, "status": args.status, "source": args.source}))
        if cmd == "save-dataset-item":
            spec = args.spec
            allowed = {"input", "expectedOutput", "metadata", "revision", "status"}
            if not isinstance(spec, dict) or set(spec) - allowed or spec.get("input") is None:
                raise invalid("Sample spec needs input; optional fields: expectedOutput, metadata, revision, status. New manual cases belong in GOLDEN/LEGACY; TRACE only accepts imports.")
            if "status" in spec and spec["status"] not in ("LEGACY", "DRAFT", "CONFIRMED", "ARCHIVED"):
                raise invalid("Unknown sample status.")
            if spec.get("status") == "CONFIRMED" and (spec.get("expectedOutput") is None or isinstance(spec["expectedOutput"], str) and not spec["expectedOutput"].strip()):
                raise invalid("CONFIRMED samples require an expected answer or evaluation criteria.")
            if args.item_id and (type(spec.get("revision")) is not int or spec["revision"] < 1):
                raise invalid("Editing a sample requires its current positive revision.")
            suffix = "/" + _part(args.item_id) if args.item_id else ""
            return write("PUT" if args.item_id else "POST", f"/datasets/{args.dataset_id}/items{suffix}", spec)
        if cmd == "replay-create":
            if not args.agent_version.strip() or len(args.agent_version) > 255:
                raise invalid("Agent version must be 1..255 characters.")
            if not args.idempotency_key.strip() or len(args.idempotency_key) > 128:
                raise invalid("Idempotency key must be 1..128 characters.")
            if not 60 <= args.timeout_seconds <= 86400: raise invalid("Timeout must be 60..86400 seconds.")
            if args.item_ids is not None and (not args.item_ids or len(set(args.item_ids)) != len(args.item_ids)):
                raise invalid("Selected sample IDs must be nonempty and unique.")
            body = {"datasetId": args.dataset_id, "agentVersion": args.agent_version,
                    "idempotencyKey": args.idempotency_key, "timeoutSeconds": args.timeout_seconds}
            if args.source_run_id: body["sourceRunId"] = args.source_run_id
            if args.item_ids is not None: body["itemIds"] = args.item_ids
            return write("POST", "/replay-runs", body)
        if cmd in ("replay-runs", "comparisons"):
            return out(request("GET", "/" + cmd, params={"datasetId": args.dataset_id}))
        if cmd in ("replay-status", "comparison-status"):
            return poll(("/replay-runs/" if cmd == "replay-status" else "/comparisons/") + _part(args.id),
                        TERMINAL_RUN if cmd == "replay-status" else TERMINAL_COMPARISON)
        if cmd in ("replay-items", "replay-attempts", "comparison-items"):
            path = (f"/comparisons/{_part(args.id)}/items" if cmd == "comparison-items" else
                    f"/replay-runs/{_part(args.id)}/" + ("execution-items" if cmd == "replay-items" else "attempts"))
            return out(request("GET", path, params={"page": args.page, "pageSize": args.page_size,
                                                   "verdict": getattr(args, "verdict", None)}))
        if cmd == "replay-export":
            run = request("GET", "/replay-runs/" + _part(args.id))
            items = all_pages(f"/replay-runs/{_part(args.id)}/execution-items")
            if len(items) != run["plannedCount"]: raise error("Frozen sample count mismatch.", code="REPLAY_CHANGED")
            manifest = {"schemaVersion": 1, "baseUrl": client.base_url,
                        "run": {k: run[k] for k in ("id", "datasetId", "agentVersion", "plannedCount")}, "items": items}
            # The execution projection is intentional; never export gold or arbitrary server fields to the runner.
            manifest["items"] = [{"id": i["id"], "input": i["input"], "traceAttributes": _attributes(i["id"], args.id)} for i in items]
            filename = _write_json(args.output, manifest, exclusive=True)
            return out({"output_file": filename, "runId": args.id, "sampleCount": len(items), "schemaVersion": 1})
        if cmd == "replay-execute":
            return execute(client, args, request, all_pages, out, dry_run, invalid, error)
        if cmd == "replay-attempt-create":
            return write("POST", f"/replay-runs/{_part(args.id)}/attempts", {"itemId": args.item_id})
        if cmd == "replay-attempt-finish":
            if args.trace_id and not re.fullmatch(r"[0-9a-fA-F]{16,64}", args.trace_id): raise invalid("Invalid Trace ID.")
            if args.status == "SUCCEEDED" and not args.trace_id: raise invalid("Successful execution requires --trace-id.")
            if args.error_message and len(args.error_message) > 1024: raise invalid("Error message exceeds 1024 characters.")
            body = {"status": args.status}
            if args.trace_id: body["traceId"] = args.trace_id
            if args.error_message: body["errorMessage"] = args.error_message
            return write("PUT", f"/replay-runs/{_part(args.id)}/attempts/{_part(args.attempt_id)}", body)
        if cmd in ("replay-complete", "replay-reconcile"):
            return write("POST", f"/replay-runs/{_part(args.id)}/" + cmd.removeprefix("replay-"))
        if cmd == "comparison-create":
            if not all(math.isfinite(v) for v in (args.epsilon, args.threshold, args.score_min, args.score_max)):
                raise invalid("Scoring values must be finite.")
            if args.epsilon < 0 or args.score_min >= args.score_max or not args.score_min <= args.threshold <= args.score_max:
                raise invalid("Invalid scoring range, threshold or epsilon.")
            body = {"currentRunId": args.current_run_id, "evaluatorId": args.evaluator_id,
                    "epsilon": args.epsilon, "threshold": args.threshold, "scoreMin": args.score_min,
                    "scoreMax": args.score_max, "lowerIsBetter": args.lower_is_better}
            if args.baseline_run_id: body["baselineRunId"] = args.baseline_run_id
            if args.evaluator_params is not None:
                if not isinstance(args.evaluator_params, dict): raise invalid("Evaluator params must be an object.")
                body["evaluatorParams"] = args.evaluator_params
            return write("POST", "/comparisons", body)
        if cmd == "comparison-spans":
            return out(request("GET", f"/comparisons/{_part(args.id)}/items/{_part(args.item_id)}/spans", params={"side": args.side}))
    except FileExistsError as exc:
        raise error("Output/journal already exists; choose a new path and inspect previous execution before retrying.", code="FILE_EXISTS") from exc
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise error("Invalid replay file/response or local IO failure: " + type(exc).__name__, code="REPLAY_IO_ERROR") from exc
    raise invalid("Unsupported replay command.")


def execute(client, args, request, all_pages, out, dry_run, invalid, error):
    manifest = json.loads(Path(args.manifest).expanduser().read_text(encoding="utf-8"))
    if manifest.get("schemaVersion") != 1 or manifest.get("baseUrl") != client.base_url:
        raise invalid("Manifest version/service does not match this project configuration.")
    run_id = manifest["run"]["id"]
    path = "/replay-runs/" + _part(run_id)
    run = request("GET", path)
    if run["status"] != "RUNNING": raise error("Replay is not accepting execution.", code="REPLAY_NOT_RUNNING")
    expected_run = {k: run[k] for k in ("id", "datasetId", "agentVersion", "plannedCount")}
    items = all_pages(path + "/execution-items")
    items = [{"id": i["id"], "input": i["input"], "traceAttributes": _attributes(i["id"], run_id)} for i in items]
    if manifest["run"] != expected_run or manifest["items"] != items or len(items) != run["plannedCount"]:
        raise error("Local samples differ from the server's frozen run; export again.", code="REPLAY_MANIFEST_MISMATCH")
    if not items or len({i["id"] for i in items}) != len(items): raise invalid("Manifest samples must be nonempty and unique.")
    if all_pages(path + "/attempts"):
        raise error("Run already has execution attempts. Inspect attempts/journal; resume callbacks explicitly or create a new run.", code="REPLAY_ALREADY_STARTED")
    if Path(args.journal).expanduser().exists(): raise FileExistsError(args.journal)
    if ":" not in args.adapter: raise invalid("Adapter must be Python module:function.")
    if not args.yes:
        dry_run("LOCAL", args.adapter, {"run": expected_run, "sampleCount": len(items),
                                      "manifest": args.manifest, "journal": args.journal,
                                      "actions": ["register attempts", "execute Agent", "report results", "complete run"]})
        return 0
    module, function = args.adapter.rsplit(":", 1)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            adapter = getattr(importlib.import_module(module), function)
        if not callable(adapter): raise TypeError("Adapter is not callable")
    except (ImportError, AttributeError, TypeError) as exc:
        raise invalid("Cannot load the requested Agent adapter.") from exc
    journal = {"schemaVersion": 1, "baseUrl": client.base_url, "runId": run_id, "attempts": [], "complete": False}
    journal_file = _write_json(args.journal, journal, exclusive=True)

    def save(): _write_json(journal_file, journal)

    failures = 0
    for item in items:
        entry = {"itemId": item["id"], "stage": "REGISTERING"}
        journal["attempts"].append(entry); save()
        attempt = request("POST", path + "/attempts", body={"itemId": item["id"], "onlyIfNotStarted": True})
        entry.update(attemptId=attempt["id"], stage="EXECUTING"); save()
        try:
            # No expectedOutput/metadata, service credentials or callback IDs reach the Agent.
            # Adapter must end/flush its real root span before returning the Trace ID.
            with contextlib.redirect_stdout(sys.stderr):
                result = adapter(copy.deepcopy(item["input"]), copy.deepcopy(item["traceAttributes"]))
            trace = result.get("traceId") if isinstance(result, dict) else result
            if not isinstance(trace, str) or not re.fullmatch(r"[0-9a-fA-F]{16,64}", trace):
                raise ValueError("Adapter must return a real Trace ID")
            outcome = {"status": "SUCCEEDED", "traceId": trace}
        except Exception as exc:
            failures += 1
            outcome = {"status": "FAILED", "errorMessage": type(exc).__name__}
        # Persist the exact outcome BEFORE callback: interrupted callbacks can be resumed without re-executing.
        entry.update(stage="REPORTING", outcome=outcome); save()
        request("PUT", path + "/attempts/" + _part(attempt["id"]), body=outcome)
        entry["stage"] = "REPORTED"; save()
    journal["completionStage"] = "REPORTING"; save()
    request("POST", path + "/complete")
    journal["complete"] = True; journal["completionStage"] = "REPORTED"; save()
    return out({"runId": run_id, "executed": len(items), "succeeded": len(items) - failures,
                "failed": failures, "journal_file": journal_file, "status": "COLLECTING"})

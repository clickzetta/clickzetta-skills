"""Exercise the packaged CLI against a stateful HTTP service and a local Agent adapter."""
import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import singsight


class ReplayServer(BaseHTTPRequestHandler):
    calls = []
    attempts = []
    status = "RUNNING"
    items = []
    fail_callback = False

    def log_message(self, *args): pass

    def handle_request(self):
        state = type(self)
        url = urlparse(self.path)
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"null")
        state.calls.append((self.command, url.path, body))
        status, data = 200, None
        if url.path.endswith("generateAuthToken"):
            data = {"token": "unit-test-token"}
        elif self.headers.get("Authorization") != "Bearer unit-test-token":
            status = 401
        elif url.path.endswith("/execution-items") or url.path.endswith("/items"):
            records = state.items
            if "/datasets/" in url.path:
                records = [{**i, "expectedOutput": "DO NOT SEND TO AGENT", "originalTraceId": None} for i in records]
            page = int(parse_qs(url.query).get("page", ["1"])[0])
            size = int(parse_qs(url.query).get("pageSize", ["100"])[0])
            data = {"items": records[(page-1)*size:page*size], "page": page, "pageSize": size, "total": len(records)}
        elif url.path.endswith("/attempts"):
            if self.command == "GET":
                data = {"items": state.attempts, "page": 1, "pageSize": 200, "total": len(state.attempts)}
            elif body.get("onlyIfNotStarted") and any(a["itemId"] == body["itemId"] for a in state.attempts):
                status = 409
            else:
                data = {"id": "attempt_" + str(len(state.attempts)), "itemId": body["itemId"], "status": "RUNNING"}
                state.attempts.append(data)
        elif "/attempts/" in url.path:
            if state.fail_callback: status = 503
            else:
                index = int(url.path.rsplit("_", 1)[1])
                state.attempts[index].update(body)
        elif url.path.endswith("/complete"):
            state.status = "COLLECTING"; data = {"id": "replay_one", "status": state.status}
        elif url.path.endswith("/comparisons"):
            data = {"id": "comparison_one", "status": "RUNNING", "spec": body}
        elif "/comparisons/" in url.path:
            data = {"id": "comparison_one", "status": "COMPLETE", "paired": 2, "unpaired": 1}
        elif "/replay-runs/" in url.path:
            data = {"id": "replay_one", "datasetId": 7, "agentVersion": "v2", "status": state.status, "plannedCount": len(state.items)}
        elif url.path.endswith("/replay-runs"):
            data = {"id": "replay_created", **(body or {})}
        else:
            data = {"received": body}
        payload = {"success": status < 400, "data": data, "message": "test failure" if status >= 400 else None}
        encoded = json.dumps(payload).encode()
        self.send_response(status); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)

    do_GET = do_POST = do_PUT = handle_request


class ReplayCliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), ReplayServer)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        config = self.root / "config.toml"
        config.write_text(f'[projects.test]\nbase_url = "{self.url}"\napi_key_env = "REPLAY_TEST_KEY"\n')
        self.env = mock.patch.dict(os.environ, {"SINGSIGHT_CONFIG": str(config), "REPLAY_TEST_KEY": "private-api-key"})
        self.env.start(); self.cache = mock.patch.object(singsight, "CACHE_DIR", self.root / "cache"); self.cache.start()
        ReplayServer.calls = []; ReplayServer.attempts = []; ReplayServer.status = "RUNNING"; ReplayServer.fail_callback = False
        ReplayServer.items = [self.item(i) for i in range(3)]
        self.manifest = self.root / "samples.json"; self.journal = self.root / "journal.json"

    def tearDown(self):
        self.cache.stop(); self.env.stop(); self.tmp.cleanup()

    @staticmethod
    def item(i):
        return {"id": "sample_" + str(i), "input": {"question": str(i)},
                "traceAttributes": {"singsight_dataset_identifier": "sample_" + str(i), "singsight_replay_run_id": "replay_one"}}

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err): code = singsight.main(list(argv))
        return code, json.loads(out.getvalue()) if out.getvalue() else None, json.loads(err.getvalue()) if err.getvalue() else None

    def export(self):
        code, out, err = self.cli("replay-export", "replay_one", "--output", str(self.manifest))
        self.assertEqual((code, err), (0, None)); return out

    def execute(self, *extra):
        return self.cli("replay-execute", "--manifest", str(self.manifest), "--journal", str(self.journal),
                        "--adapter", "test_agent:run", *extra)

    def test_export_all_pages_without_truncating_long_inputs_or_gold(self):
        ReplayServer.items = [self.item(i) for i in range(205)]
        ReplayServer.items[0]["input"] = "完整输入" * 4000
        out = self.export(); data = json.loads(self.manifest.read_text())
        self.assertEqual(out["data"]["sampleCount"], 205)
        self.assertEqual(len(data["items"]), 205)
        self.assertEqual(data["items"][0]["input"], "完整输入" * 4000)
        self.assertEqual(self.manifest.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("private-api-key", self.manifest.read_text())
        self.assertNotIn("expectedOutput", self.manifest.read_text())
        self.assertEqual(sum(p.endswith("/execution-items") for _, p, _ in ReplayServer.calls), 2)

    def test_dry_run_does_not_import_adapter_execute_or_mutate(self):
        self.export(); before = len(ReplayServer.calls)
        code, out, err = self.execute()
        self.assertEqual((code, err), (0, None)); self.assertTrue(out["dry_run"])
        self.assertFalse(self.journal.exists())
        self.assertTrue(all(m == "GET" for m, _, _ in ReplayServer.calls[before:]))

    def test_execution_keeps_failures_and_passes_only_input_and_two_attributes(self):
        self.export(); inputs = []
        adapter = types.ModuleType("test_agent")
        def run(value, attrs):
            inputs.append((value, attrs))
            if value["question"] == "1": raise RuntimeError("a sensitive error is not logged")
            return {"traceId": ("a" if value["question"] == "0" else "b") * 32}
        adapter.run = run
        with mock.patch.dict(sys.modules, {"test_agent": adapter}): code, out, err = self.execute("--yes")
        self.assertEqual((code, err), (0, None))
        self.assertEqual((out["data"]["succeeded"], out["data"]["failed"]), (2, 1))
        self.assertEqual(inputs, [(i["input"], i["traceAttributes"]) for i in ReplayServer.items])
        self.assertEqual(ReplayServer.attempts[1]["status"], "FAILED")
        self.assertEqual(ReplayServer.status, "COLLECTING")
        self.assertTrue(json.loads(self.journal.read_text())["complete"])
        self.assertEqual(self.journal.stat().st_mode & 0o777, 0o600)
        self.assertTrue(all(b["onlyIfNotStarted"] for m, p, b in ReplayServer.calls if m == "POST" and p.endswith("/attempts")))
        self.assertNotIn("sensitive", self.journal.read_text())

    def test_callback_failure_records_recoverable_outcome_and_does_not_complete_or_retry(self):
        self.export(); ReplayServer.fail_callback = True
        adapter = types.ModuleType("test_agent"); adapter.run = mock.Mock(return_value="a" * 32)
        with mock.patch.dict(sys.modules, {"test_agent": adapter}): code, _, err = self.execute("--yes")
        self.assertEqual(code, 1); self.assertFalse(err["retryable"])
        adapter.run.assert_called_once()
        journal = json.loads(self.journal.read_text())
        self.assertFalse(journal["complete"]); self.assertEqual(journal["attempts"][0]["stage"], "REPORTING")
        self.assertEqual(journal["attempts"][0]["outcome"], {"status": "SUCCEEDED", "traceId": "a" * 32})
        self.assertEqual(sum(m == "PUT" for m, _, _ in ReplayServer.calls), 1)
        self.assertFalse(any(p.endswith("/complete") for _, p, _ in ReplayServer.calls))

    def test_existing_attempt_and_existing_journal_block_reexecution(self):
        self.export(); ReplayServer.attempts = [{"id": "a", "itemId": "sample_0", "status": "SUCCEEDED"}]
        code, _, err = self.execute("--yes")
        self.assertEqual((code, err["code"]), (1, "REPLAY_ALREADY_STARTED"))
        ReplayServer.attempts = []; self.journal.write_text("previous journal")
        code, _, err = self.execute("--yes")
        self.assertEqual((code, err["code"]), (1, "FILE_EXISTS"))
        self.assertEqual(self.journal.read_text(), "previous journal")

    def test_modified_input_and_wrong_service_are_rejected_before_mutation(self):
        self.export(); original = json.loads(self.manifest.read_text())
        for key in ("input", "service"):
            data = json.loads(json.dumps(original))
            if key == "input": data["items"][0]["input"] = "changed"
            else: data["baseUrl"] = "https://other.test"
            self.manifest.write_text(json.dumps(data)); code, _, err = self.execute("--yes")
            self.assertNotEqual(code, 0); self.assertFalse(self.journal.exists())
        self.assertTrue(all(m == "GET" for m, _, _ in ReplayServer.calls))

    def test_replay_create_selection_freeze_and_preview_does_not_write(self):
        args = ["replay-create", "--dataset-id", "7", "--agent-version", "v3", "--idempotency-key", "stable-key",
                "--source-run-id", "replay_old", "--item-ids", "sample_1,sample_2"]
        code, dry, err = self.cli(*args)
        self.assertEqual((code, err), (0, None)); self.assertFalse(ReplayServer.calls)
        code, out, err = self.cli(*args, "--yes")
        self.assertEqual((code, err), (0, None))
        self.assertEqual(ReplayServer.calls[-1][2], dry["request"]["body"])
        self.assertEqual(dry["request"]["body"]["itemIds"], ["sample_1", "sample_2"])

    def test_sample_update_requires_revision_and_original_endpoint_remains_available(self):
        code, _, err = self.cli("save-dataset-item", "7", "--item-id", "sample_1", "--spec", '{"input":"hi"}')
        self.assertEqual((code, err["code"]), (2, "INVALID_ARGUMENT"))
        code, out, err = self.cli("save-dataset-item", "7", "--spec", '{"input":"hi","expectedOutput":"answer"}')
        self.assertEqual((code, err), (0, None)); self.assertTrue(out["dry_run"])
        code, out, err = self.cli("dataset-items", "7")
        self.assertEqual(out["data"]["items"][0]["expectedOutput"], "DO NOT SEND TO AGENT")

    def test_comparison_and_recovery_commands(self):
        code, dry, err = self.cli("comparison-create", "--current-run-id", "replay_two", "--baseline-run-id", "replay_one", "--evaluator-id", "4")
        self.assertEqual((code, err), (0, None)); self.assertEqual(dry["request"]["body"]["baselineRunId"], "replay_one")
        self.assertEqual(dry["request"]["body"]["epsilon"], .01)
        code, _, err = self.cli("comparison-create", "--current-run-id", "replay_two", "--evaluator-id", "4", "--epsilon", "nan")
        self.assertEqual((code, err["code"]), (2, "INVALID_ARGUMENT"))
        self.cli("comparison-create", "--current-run-id", "replay_two", "--evaluator-id", "4", "--yes")
        self.assertNotIn("baselineRunId", ReplayServer.calls[-1][2])
        code, out, err = self.cli("comparison-status", "comparison_one", "--wait", "1")
        self.assertEqual((code, out["data"]["status"], err), (0, "COMPLETE", None))
        code, out, err = self.cli("replay-attempt-finish", "replay_one", "a", "--status", "FAILED", "--error-message", "timeout")
        self.assertEqual(out["request"]["body"], {"status": "FAILED", "errorMessage": "timeout"})


if __name__ == "__main__": unittest.main()

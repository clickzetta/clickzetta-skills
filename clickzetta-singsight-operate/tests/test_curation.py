"""Sample curation commands use the real CLI with a local HTTP fixture only."""
import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import singsight


class Server(BaseHTTPRequestHandler):
    calls = []
    reject = False
    def log_message(self, *args): pass
    def request(self):
        url = urlparse(self.path)
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"null")
        if url.path.endswith("generateAuthToken"):
            data = {"token": "local-token", "expireTime": 4102444800000}
        else:
            type(self).calls.append((self.command,url.path,parse_qs(url.query),body))
            data = {"received": body}
        status = 409 if type(self).reject and self.command == "POST" else 200
        payload = {"success":status==200,"data":data,"code":"8106" if status==409 else "200","message":"TRACE datasets only accept real Trace imports"}
        text=json.dumps(payload).encode(); self.send_response(status); self.end_headers(); self.wfile.write(text)
    do_GET=do_POST=do_PUT=request


class CurationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server=HTTPServer(("127.0.0.1",0),Server)
        threading.Thread(target=cls.server.serve_forever,daemon=True).start()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close()
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); p=Path(self.tmp.name)
        self.config=p/"config.toml"; self.config.write_text(f'default_project="test"\n[projects.test]\nbase_url="http://127.0.0.1:{self.server.server_port}"\napi_key_env="LOCAL_TEST_KEY"\n')
        self.env=mock.patch.dict(os.environ,{"LOCAL_TEST_KEY":"local-fixture","SINGSIGHT_CONFIG":str(self.config)})
        self.env.start();self.cache=mock.patch.object(singsight,"CACHE_DIR",p/"cache");self.cache.start()
        Server.calls=[];Server.reject=False
    def tearDown(self):self.cache.stop();self.env.stop();self.tmp.cleanup()
    def cli(self,*args):
        out,err=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err): code=singsight.main(list(args))
        return code,json.loads(out.getvalue()) if out.getvalue() else None,json.loads(err.getvalue()) if err.getvalue() else None
    def test_defaults_and_kind_keep_legacy_default(self):
        code,out,_=self.cli("create-dataset","--name","old")
        self.assertEqual(code,0);self.assertNotIn("kind",out["request"]["body"])
        for kind in ("TRACE","GOLDEN","LEGACY"):
            code,out,_=self.cli("create-dataset","--name","named","--kind",kind)
            self.assertEqual(out["request"]["body"]["kind"],kind)
        _,out,_=self.cli("dataset-defaults");self.assertTrue(out["dry_run"]);self.assertFalse(Server.calls)
        self.cli("dataset-defaults","--yes");self.assertEqual(Server.calls[-1][:2],("POST","/open/api/v1/eval/datasets/defaults"))
    def test_list_filters_stats_and_evidence(self):
        self.cli("dataset-items","7","--status","CONFIRMED","--source","MANUAL","--query","a,b")
        self.assertEqual(Server.calls[-1][2],{"page":["1"],"pageSize":["100"],"status":["CONFIRMED"],"source":["MANUAL"],"query":["a,b"]})
        self.cli("dataset-stats","7");self.assertTrue(Server.calls[-1][1].endswith("/items/stats"))
        self.cli("dataset-trace-spans","7","a"*32);self.assertTrue(Server.calls[-1][1].endswith("/spans"))
    def test_status_and_collect_preview_match_confirmed_requests(self):
        refs='[{"id":"old_manual","revision":5}]'
        for args,path in ((["dataset-item-status","7","--items",refs,"--status","CONFIRMED"],"status"),(["collect-dataset-items","7","--items",refs,"--target-dataset-id","9"],"collect")):
            Server.calls=[];code,preview,err=self.cli(*args);self.assertEqual((code,err),(0,None));self.assertFalse(Server.calls)
            code,_,err=self.cli(*args,"--yes");self.assertEqual((code,err),(0,None))
            self.assertEqual(Server.calls[-1][3],preview["request"]["body"]);self.assertTrue(Server.calls[-1][1].endswith("/items/"+path))
    def test_sample_preserves_metadata_revision_and_status(self):
        spec={"input":"old","expectedOutput":"answer","metadata":{"tags":{"legacy":True}},"status":"CONFIRMED","revision":5}
        code,out,err=self.cli("save-dataset-item","7","--item-id","old_manual","--spec",json.dumps(spec))
        self.assertEqual((code,err),(0,None));self.assertEqual(out["request"]["body"],spec);self.assertFalse(Server.calls)
        self.cli("save-dataset-item","7","--item-id","old_manual","--spec",json.dumps(spec),"--yes")
        self.assertEqual(Server.calls[-1][0],"PUT");self.assertEqual(Server.calls[-1][3],spec)
    def test_invalid_refs_never_write_and_type_error_has_guidance(self):
        for refs in ('[]','[{"id":"x","revision":0}]','[{"id":"x","revision":2},{"id":"x","revision":2}]'):
            code,_,err=self.cli("dataset-item-status","7","--items",refs,"--status","CONFIRMED","--yes")
            self.assertEqual((code,err["code"]),(2,"INVALID_ARGUMENT"));self.assertFalse(Server.calls)
        Server.reject=True
        code,_,err=self.cli("save-dataset-item","7","--spec",'{"input":"new"}',"--yes")
        self.assertEqual(code,1);self.assertEqual(err["code"],"8106");self.assertIn("collect-dataset-items",err["next_action"]);self.assertFalse(err["retryable"])
        self.assertEqual(len(Server.calls),1)

if __name__=="__main__":unittest.main()

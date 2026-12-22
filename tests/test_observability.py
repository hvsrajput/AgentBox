"""Fixture-only coverage for the optional AgentBox console."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch

from src.observability.analysis import audit, audit_export, load_policy, simulate
from src.observability.recording import RecorderSink, redact, redact_trace
from src.observability.server import Console, Runs
from src.observability.storage import History, MAX_FEED
from src.observability.trace import MAX_TRACE, make_trace
from src.runtime import run
from src.tracing.validator import validate
from src.workspaces import workspace

ROOT = Path(__file__).resolve().parents[1]
BOOT = dict(tools=dict(allowed=["read_file", "write_file", "shell"], shell=dict(allowed_commands=["ls"])),
            budget=dict(max_tool_calls=8, max_seconds=10))


def request(tool, **args):
    return {"tool_call":{"name":tool,"args":args}}


def fixture():
    task = {"script":[{"text":"Inspect café"},
                      request("read_file", path="notes"),
                      request("shell",command="date"),
                      request("write_file",path="summary",content="Approved ☕")]}
    with workspace() as folder:
        raw = run(task, BOOT, Path(folder), execute=lambda *_:"recorded output")
    return raw


def model(raw=None):
    return make_trace(json.dumps(fixture() if raw is None else raw).encode())


class TraceTests(unittest.TestCase):
    def test_real_recorder_shape(self):
        raw = fixture()
        self.assertEqual(validate(raw), [])
        trace = model(raw)
        self.assertEqual(trace.summary()["calls"], 3)
        self.assertEqual(trace.totals["blocked"], 1)
        self.assertEqual(len(trace.events),len(raw["steps"])+len(raw["lifecycle"]))

    def test_order_and_unknown_types(self):
        trace = model({"steps":[{"type":"future_type","sequence":2},{"type":"llm","sequence":1,"output":"x"}]})
        self.assertEqual([e["kind"] for e in trace.events],["llm","future_type"])

    def test_partial_empty(self):
        trace = model({"steps":[]})
        self.assertEqual(trace.events,[])
        self.assertEqual(trace.summary()["status"],"unknown")
        self.assertIsNone(trace.hypothetical())

    def test_invalid_inputs(self):
        for data in (b"no",b'{"steps": 1}',b'{"steps":[[]]}',b'{"steps":[],"schema_version":"2"}',
                     b'{"steps":[],"steps":[]}',b'{"steps":[],"bad":NaN}',b'{"steps":[],"bad":1e999}'):
            with self.subTest(data=data), self.assertRaises(ValueError):
                make_trace(data)

    def test_size_limit(self):
        with self.assertRaisesRegex(ValueError,"too large"):
            make_trace(b" "*(MAX_TRACE+1))

    def test_search_and_pagination(self):
        trace = model()
        records = trace.list_events("blocked","date",0,50)["events"]
        self.assertTrue(records)
        self.assertTrue(all(r["status"]=="blocked" for r in records))
        self.assertEqual(trace.list_events("all","",1,1)["events"][0]["id"],2)

    def test_unicode_and_long_evidence(self):
        raw={"steps":[{"type":"llm","output":"🧪"*18000}]}
        trace=model(raw)
        self.assertEqual(trace.detail(1)["raw"]["output"],raw["steps"][0]["output"])
        self.assertLessEqual(len(trace.events[0]["preview"]),260)

    def test_old_trace_without_timing(self):
        trace=model({"steps":[{"type":"tool_call","tool":"read_file","args":{"path":"a"}},
                              {"type":"tool_result","success":True,"result":"old"}]})
        self.assertIsNone(trace.events[-1]["elapsed"])
        self.assertEqual(trace.reconstruct(2)["files"][0]["content"],"old")

    def test_missing_policy_snapshot_incomplete(self):
        trace=model({"steps":[],"policy":{"allowed_tools":12,"max_tool_calls":10}})
        self.assertIsNone(trace.hypothetical())

    def test_many_events_bounded_page(self):
        trace=model({"steps":[{"type":"llm","sequence":i,"output":"isolated synthetic capacity fixture"}
                              for i in range(10000)]})
        data=trace.list_events("text","synthetic",6950,50)
        self.assertEqual((data["total"],len(data["events"]),data["events"][0]["id"]),(10000,50,6951))


class ReplayTests(unittest.TestCase):
    def test_seek_prefix_and_workspace_state(self):
        trace = model()
        write = next(e for e in trace.events if e["tool"]=="write_file" and e["kind"]=="tool_call")
        self.assertFalse(any(f["path"]=="summary" for f in trace.reconstruct(write["id"])["files"]))
        final = trace.reconstruct(len(trace.events))
        self.assertEqual(final["files"][-1]["content"],"Approved ☕")
        trace.reconstruct(1)
        self.assertEqual(trace.reconstruct(len(trace.events)),final)

    def test_future_result_hidden_in_replay(self):
        trace = model()
        tool = trace.requests[0]["id"]
        self.assertIsNone(trace.detail(tool)["result"])
        self.assertEqual(trace.detail(tool)["status"],"requested")
        self.assertEqual(trace.detail(tool,associated=True)["result"]["result"],"recorded output")

    def test_charges_include_denial(self):
        trace=model()
        self.assertEqual(trace.detail(trace.requests[1]["id"])["counts"]["requests"],2)
        self.assertEqual(trace.events[-1]["counts"]["blocked"],1)

    def test_successful_shell_makes_existing_evidence_uncertain(self):
        trace=model({"steps":[{"type":"tool_call","tool":"read_file","args":{"path":"a"}},
                             {"type":"tool_result","success":True,"result":"old"},
                             {"type":"tool_call","tool":"shell","args":{"command":"ls"}},
                             {"type":"tool_result","success":True,"result":"a"}]})
        self.assertTrue(trace.reconstruct(4)["files"][0]["possibly_changed"])

    def test_reconstruction_never_executes(self):
        trace=model()
        with patch("subprocess.Popen",side_effect=AssertionError("Operation dispatched")):
            for index in range(len(trace.events),0,-1):
                trace.detail(index)
                trace.reconstruct(index)


class SimulationAuditTests(unittest.TestCase):
    def test_reproduces_and_compares_original(self):
        trace=model()
        result=simulate(trace,trace.hypothetical())
        self.assertEqual(result["changed"],0)
        self.assertEqual(result["counts"],{"allowed":2,"blocked":1})
        policy=trace.hypothetical()
        policy["tools"]["shell"]["allowed_commands"]=["date"]
        self.assertEqual(simulate(trace,policy)["changed"],1)
        self.assertEqual(trace.hypothetical()["tools"]["shell"]["allowed_commands"],["ls"])

    def test_invalid_input(self):
        for policy in ({"tools":None},"bad",{"tools":{},"budget":{"max_seconds":-1,"max_tool_calls":2}}):
            with self.assertRaises(ValueError):
                simulate(model(),policy)
        with self.assertRaisesRegex(ValueError,"anchors"):
            load_policy("base: &a [1, 2]\nother: *a")

    def test_approval_and_budget(self):
        trace=model()
        policy=trace.hypothetical()
        policy["tools"]["require_approval"]=["read_file"]
        policy["budget"]["max_tool_calls"]=1
        rows=simulate(trace,policy)["rows"]
        self.assertEqual([(r["simulated"],r["charged"]) for r in rows],
                         [("needs_approval",1),("not_reached",0),("not_reached",0)])

    def test_time_estimate_and_missing_time(self):
        trace=model({"steps":[{"type":"tool_call","elapsed_ms":1500,"tool":"read_file","args":{"path":"a"}}]})
        policy=load_policy("tools: {allowed: [read_file]}\nbudget: {max_tool_calls: 1, max_seconds: 1}")
        self.assertEqual(simulate(trace,policy)["rows"][0]["simulated"],"not_reached")
        absent=model({"steps":[{"type":"tool_call","tool":"read_file","args":{"path":"a"}}]})
        self.assertEqual(simulate(absent,policy)["rows"][0]["timing"],"indeterminate")

    def test_simulation_preserves_trace_and_dispatches_nothing(self):
        trace=model()
        before=json.dumps(trace.raw)
        with patch("subprocess.Popen",side_effect=AssertionError("Command dispatched")):
            simulate(trace,trace.hypothetical())
        self.assertEqual(json.dumps(trace.raw),before)

    def test_audit_summary_and_stable_findings(self):
        trace=model()
        result=audit(trace)
        self.assertEqual(audit(trace),result)
        self.assertEqual(result["summary"]["counts"]["blocked"],1)
        blocked=next(f for f in result["findings"] if f["classification"]=="blocked")
        self.assertEqual(trace.detail(blocked["event"])["raw"]["decision"],"blocked")

    def test_audit_zero_calls_and_incomplete(self):
        result=audit(model({"steps":[],"calls":0}))
        self.assertEqual(result["summary"]["calls"],0)
        self.assertIn("Incomplete execution evidence",[f["title"] for f in result["findings"]])

    def test_audit_export_escapes_and_omits_evidence(self):
        trace=model({"steps":[],"task":"confidential","run_id":"<img src=x onerror=void(0)>","calls":10})
        report=audit(trace)
        page,mime=audit_export(report,"html")
        self.assertEqual(mime,"text/html")
        self.assertIn("&lt;img",page)
        self.assertNotIn("<img",page)
        self.assertNotIn("confidential",page)
        self.assertNotIn("evidence",json.loads(audit_export(report,"json")[0])["findings"][0])
        self.assertIn("# AgentBox execution audit",audit_export(report,"md")[0])

    def test_credential_redaction(self):
        value=redact({"password":"never-store","message":"token=private-token", "plain":"ordinary output"})
        self.assertEqual(value,{"password":"[redacted]","message":"token=[redacted]","plain":"ordinary output"})
        raw={"steps":[dict(type="tool_call",call_id="call-001",args={"path":".env","content":"private"}),
                      dict(type="llm",call_id="call-001",output="private"),
                      dict(type="tool_result",call_id="call-001",result="private")]}
        self.assertNotIn("private",json.dumps(redact_trace(raw)))
        self.assertIn("private",json.dumps(raw))


class StorageTests(unittest.TestCase):
    def test_persistence_filter_delete_and_original_trace(self):
        raw=fixture()
        with tempfile.TemporaryDirectory() as path, patch.dict(os.environ,{"AGENTBOX_HISTORY_DIR":path}):
            sink=RecorderSink(raw["run_id"])
            sink.submit(dict(event="observation_task",task="Planning notes",max_calls=8))
            for step in raw["steps"]:
                sink.submit(step)
            sink.finish(raw)
            history=History()
            self.assertEqual(history.list("Planning",tool="shell")["total"],1)
            self.assertEqual(history.list("unknown")["total"],0)
            record=history.saved(raw["run_id"])
            self.assertEqual(json.loads(record["trace"]),raw)
            history.delete([raw["run_id"]])
            self.assertEqual(history.list()["total"],0)

    def test_event_cursor_gap_and_bounded_buffer(self):
        progress=(time.time(),"read_file",1,0,"[]",None,None,None)
        with tempfile.TemporaryDirectory() as path:
            history=History(path)
            history.start(("left","first",os.getpid(),time.time(),time.time(),5))
            history.start(("right","second",os.getpid(),time.time(),time.time(),5))
            history.append("left",[{"kind":"one"}],progress)
            cursor=history.monitor(0)["events"][0]["cursor"]
            history.append("right",[{"kind":"two"}],progress)
            self.assertEqual([e["run"] for e in history.monitor(cursor)["events"]],["right"])
            history.append("left",[{"kind":"event"}]*(MAX_FEED+2),progress)
            self.assertTrue(history.monitor(cursor)["gap"])
            with history.connect() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone()[0],MAX_FEED)

    def test_retention_preserves_newest(self):
        with tempfile.TemporaryDirectory() as path,patch.dict(os.environ,{"AGENTBOX_HISTORY_RUNS":"1"}):
            history=History(path)
            for key in ("old","new"):
                history.start((key,key,os.getpid(),time.time(),time.time(),5))
                history.finish(key,"completed",1,None,"completed",b"data")
            self.assertIsNone(history.saved("old"))
            self.assertIsNotNone(history.saved("new"))

    def test_refuses_public_storage_directory(self):
        with tempfile.TemporaryDirectory() as path:
            os.chmod(path,0o755)
            with self.assertRaisesRegex(ValueError,"0700"):
                History(path)

    def test_best_effort_storage_failure(self):
        with patch("src.observability.recording.History",side_effect=OSError):
            raw=fixture()
            sink=RecorderSink(raw["run_id"])
            sink.submit(raw["steps"][0])
            sink.finish(raw)
            self.assertFalse(sink.thread.is_alive())
            self.assertEqual(validate(raw),[])

    def test_default_cli_never_initializes_history(self):
        with tempfile.TemporaryDirectory() as path:
            env=dict(os.environ,AGENTBOX_RECORD="0",AGENTBOX_HISTORY_DIR=path+"/history")
            task=Path(path)/"task.json"
            task.write_text('{"script":[{"text":"benign"}]}')
            out=Path(path)/"trace.json"
            result=subprocess.run([ROOT/"agentbox","run","--task",task,"--policy",ROOT/"policy.yaml","--out",out],
                                  env=env,capture_output=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertFalse((Path(path)/"history").exists())
            self.assertEqual(json.loads(out.read_text())["status"],"completed")


@contextmanager
def local_api(history=None):
    server=Console(("127.0.0.1",0),Runs(history))
    thread=Thread(target=server.serve_forever,kwargs={"poll_interval":.02})
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(1)
        assert not thread.is_alive()


@unittest.skipUnless(os.getenv("AGENTBOX_INTEGRATION")=="1","host loopback required")
class ApiTests(unittest.TestCase):
    def call(self, server, path, method="GET", body=None, headers=None, authenticated=True):
        connection=HTTPConnection("127.0.0.1",server.server_port,timeout=4)
        fields={"Host":f"127.0.0.1:{server.server_port}"}
        if authenticated:
            fields["X-AgentBox-Token"]=server.token
        if method=="POST":
            fields.update({"Origin":f"http://127.0.0.1:{server.server_port}","Content-Type":"application/json"})
        fields.update(headers or {})
        try:
            connection.request(method,path,body,fields)
            response=connection.getresponse()
            return response.status,dict(response.headers),response.read()
        finally:
            connection.close()

    def test_local_security_and_routes(self):
        with self.assertRaisesRegex(ValueError,"loopback"):
            Console(("0.0.0.0",0),Runs(None))
        with local_api() as server:
            for path,headers in (("/api/health",{"Host":"external.invalid"}),
                                 ("/api/session",{"Origin":"http://external.invalid"})):
                self.assertEqual(self.call(server,path,headers=headers)[0],403)
            self.assertEqual(self.call(server,"/api/runs",authenticated=False)[0],403)
            self.assertEqual(self.call(server,"/api/traces/import","POST",b"{}",{"Origin":"http://external.invalid"})[0],403)
            self.assertEqual(self.call(server,"/etc/passwd")[0],404)
            self.assertEqual(self.call(server,"/api/runs/%2e%2e")[0],400)
            self.assertEqual(self.call(server,"/api/execute","POST",b"{}")[0],404)
            self.assertIn("frame-ancestors 'none'",self.call(server,"/")[1]["Content-Security-Policy"])

    def test_wrong_type_and_oversized(self):
        with local_api() as server:
            self.assertEqual(self.call(server,"/api/traces/import","POST",b"{}",{"Content-Type":"text/plain"})[0],400)
            self.assertEqual(self.call(server,"/api/traces/import","POST",b"",
                                       {"Content-Length":str(MAX_TRACE+1)})[0],413)

    def test_import_replay_simulate_audit_export(self):
        raw=fixture()
        with local_api() as server:
            status,_,body=self.call(server,"/api/traces/import","POST",json.dumps(raw))
            self.assertEqual(status,201)
            key=json.loads(body)["key"]
            prefix=f"/api/runs/{key}"
            self.assertEqual(self.call(server,prefix+"/event?i=1&workspace=1")[0],200)
            self.assertEqual(self.call(server,"/api/policy/simulate","POST",
                                       json.dumps({"run":key,"policy":BOOT}))[0],200)
            self.assertEqual(self.call(server,prefix+"/audit?format=html")[0],200)
            self.assertEqual(json.loads(self.call(server,prefix+"/raw")[2]),raw)

    def test_three_and_five_real_cli_processes_record_without_server(self):
        for size in (3,5):
            with self.subTest(size=size),tempfile.TemporaryDirectory() as db,workspace() as outputs:
                folder=Path(outputs)
                task=folder/"task.json"
                task.write_text(json.dumps({"task":"Concurrent benign observation","script":[
                    request("shell",command='python3 -c "import time; time.sleep(2)"')]}))
                env=dict(os.environ,AGENTBOX_RECORD="1",AGENTBOX_HISTORY_DIR=db)
                def launch(index):
                    return subprocess.run([ROOT/"agentbox","run","--task",task,"--policy",ROOT/"policy.yaml",
                                           "--out",folder/f"trace-{index}.json"],env=env,capture_output=True,timeout=25)
                with ThreadPoolExecutor(size) as pool:
                    pending=[pool.submit(launch,i) for i in range(size)]
                    history=History(db)
                    peak=0
                    while not all(f.done() for f in pending):
                        observed=history.monitor(0)
                        peak=max(peak,sum(r["status"]=="running" for r in observed["agents"]))
                        time.sleep(.12)
                    self.assertTrue(all(f.result().returncode==0 for f in pending))
                self.assertEqual(peak,size)
                rows=History(db).list()["rows"]
                self.assertEqual(len({r["id"] for r in rows}),size)
                self.assertTrue(all(r["status"]=="completed" and r["available"] for r in rows))

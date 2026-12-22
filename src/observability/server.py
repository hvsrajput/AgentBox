"""Loopback-only read-only console. The only writes are imports and history removal."""
import argparse
from collections import OrderedDict
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import sqlite3
import sys
from threading import BoundedSemaphore, Lock
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .analysis import audit, audit_export, load_policy, simulate
from .evaluations import Evaluations, MAX_REPORT, export_report
from .storage import History, ROOT
from .trace import ID, MAX_TRACE, decode, json_bytes, make_trace

ASSETS = {"/": ("index.html","text/html"), "/style.css": ("style.css","text/css"), "/icon.svg": ("icon.svg","image/svg+xml"),
          "/app.js": ("app.js","text/javascript"), "/views.js": ("views.js","text/javascript"),
          "/ui.js": ("ui.js","text/javascript"), "/evaluation.js": ("evaluation.js","text/javascript")}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
       "img-src 'self' blob:; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
TERMINAL = ("completed","budget_exceeded","stopped","error")


def integer(value, maximum, minimum=0):
    if not isinstance(value, (str,int)) or isinstance(value, bool):
        raise ValueError("Invalid numeric argument.")
    if isinstance(value, str) and not re.fullmatch(r"[0-9]{1,12}",value):
        raise ValueError("Invalid numeric argument.")
    result = int(value)
    if not minimum<=result<=maximum:
        raise ValueError("Numeric argument is outside the supported range.")
    return result


def day(value, end=False, zone="UTC"):
    if not value:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",value):
        raise ValueError("Use an ISO date for history filters.")
    if not re.fullmatch(r"[A-Za-z0-9_+\-]+(?:/[A-Za-z0-9_+\-]+){0,3}",zone) or len(zone)>80:
        raise ValueError("Invalid display timezone.")
    try:
        tz = ZoneInfo(zone)
        timestamp = (datetime.fromisoformat(value) + timedelta(days=int(end))).replace(tzinfo=tz)
    except (ZoneInfoNotFoundError, OverflowError) as exc:
        raise ValueError("The selected timezone or date is unavailable.") from exc
    return timestamp.timestamp()


class Runs:
    def __init__(self, history):
        self.history = history
        self.recent = OrderedDict()
        self.lock = Lock()

    def remember(self, run, storage_id=None):
        key = storage_id or run.key
        run.key = key
        with self.lock:
            self.recent[key] = run
            self.recent.move_to_end(key)
            while len(self.recent)>12 or sum(len(r.data) for r in self.recent.values()) > 20<<20:
                self.recent.popitem(last=False)
        return run

    def get(self, run_id):
        if not ID.fullmatch(run_id):
            raise ValueError("Invalid run identifier.")
        with self.lock:
            existing = self.recent.get(run_id)
            if existing:
                self.recent.move_to_end(run_id)
                return existing
        if self.history:
            saved = self.history.saved(run_id)
            if saved and saved["trace"] is not None:
                return self.remember(make_trace(saved["trace"],"Recorded terminal history",saved["task"]),run_id)
        raise KeyError("Run not found. The record may have expired or lack a stored trace.")

    def list(self):
        stored = self.history.list(size=30,recover=False)["rows"] if self.history else []
        with self.lock:
            cached = [r.summary() for r in reversed(self.recent.values())]
        known = {r["key"] for r in cached}
        return cached+[dict(key=row["id"],run_id=row["id"],task=row["task"],status=row["status"],
                           source="Recorded terminal history") for row in stored if row["available"] and row["id"] not in known]

    def delete(self, keys):
        if self.history is None:
            raise ValueError("History storage is unavailable.")
        self.history.delete(keys)
        with self.lock:
            for key in keys:
                cached = self.recent.get(key)
                if cached and cached.source=="Recorded terminal history":
                    self.recent.pop(key)


class Console(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 16

    def __init__(self, address, runs, evaluations=None):
        if address[0] != "127.0.0.1":
            raise ValueError("The console accepts IPv4 loopback only.")
        self.runs = runs
        self.evaluations = evaluations
        self.token = secrets.token_urlsafe(32)
        self.slots = BoundedSemaphore(12)
        super().__init__(address, Handler)
        self.hosts = {f"127.0.0.1:{self.server_port}",f"localhost:{self.server_port}"}

    def service_actions(self):
        if self.evaluations is not None:
            self.evaluations.refresh()

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(4)
        return sock,addr

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request,client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request,client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Request diagnostics can include sensitive in-process data.
        pass


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, status, body, content_type="application/json", download=None):
        payload = json_bytes(body) if not isinstance(body, bytes) else body
        self.send_response(status)
        self.send_header("Content-Type",content_type+"; charset=utf-8")
        self.send_header("Content-Length",str(len(payload)))
        self.send_header("Content-Security-Policy",CSP)
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Cross-Origin-Resource-Policy","same-origin")
        if download:
            self.send_header("Content-Disposition",f'attachment; filename="{download}"')
        self.end_headers()
        self.wfile.write(payload)

    def permitted(self, path):
        host = self.headers.get_all("Host", [])
        origin = self.headers.get_all("Origin", [])
        if len(host)!=1 or host[0] not in self.server.hosts or len(origin)>1:
            return False
        if origin and origin[0] != f"http://{host[0]}":
            return False
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            return False
        if path.startswith("/api/") and path not in ("/api/session","/api/health"):
            supplied = self.headers.get("X-AgentBox-Token","")
            if not supplied.isascii() or not secrets.compare_digest(supplied,self.server.token):
                return False
        if self.command == "POST" and not origin:
            return False
        return True

    def body(self, limit):
        if self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding"):
            raise ValueError("Send a bounded application/json body.")
        sizes = self.headers.get_all("Content-Length", [])
        if len(sizes)!=1 or not re.fullmatch(r"[0-9]{1,12}",sizes[0]):
            raise ValueError("A valid Content-Length is required.")
        size = int(sizes[0])
        if size>limit:
            raise OverflowError("File exceeds the upload limit.")
        body = self.rfile.read(size)
        if len(body)!=size:
            raise ValueError("The upload was incomplete.")
        return body

    def do_GET(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()

    def do_OPTIONS(self):
        self.send(405,{"error":"Cross-origin requests are unsupported."})

    def dispatch(self):
        try:
            parsed = urlsplit(self.path)
            if parsed.netloc or parsed.scheme or len(self.path)>2048:
                raise ValueError("Invalid request path.")
            path = parsed.path
            if not self.permitted(path):
                self.send(403,{"error":"Request origin, host or session is unauthorized."})
                return
            if self.command=="POST":
                return self.post(path)
            params = parse_qs(parsed.query,max_num_fields=12)
            self.get(path,lambda key,default="":params.get(key,[default])[-1])
        except KeyError:
            self.send(404,{"error":"The requested run, event or route is unavailable."})
        except OverflowError as exc:
            self.send(413,{"error":str(exc)})
        except ValueError as exc:
            self.send(400,{"error":str(exc) if type(exc) is ValueError else "Invalid input."})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except (sqlite3.Error,OSError):
            self.send(503,{"error":"Local storage is temporarily unavailable."})

    def post(self, path):
        runs = self.server.runs
        if path=="/api/traces/import":
            run = runs.remember(make_trace(self.body(MAX_TRACE)))
            self.send(201,run.summary())
        elif path=="/api/policy/simulate":
            payload = decode(self.body(96<<10))
            if not isinstance(payload,dict) or not isinstance(payload.get("run"),str):
                raise ValueError("Select a run and supply a hypothetical policy.")
            run = runs.get(payload["run"])
            self.send(200,simulate(run,load_policy(payload["yaml"]) if "yaml" in payload else payload.get("policy")))
        elif path=="/api/history/delete":
            payload = decode(self.body(16<<10))
            ids = payload.get("ids") if isinstance(payload,dict) else None
            if not isinstance(ids,list) or not 1<=len(ids)<=50 or not all(isinstance(k,str) and ID.fullmatch(k) for k in ids):
                raise ValueError("Select up to 50 valid history records.")
            runs.delete(ids)
            self.send(200,{"deleted":True})
        elif path=="/api/evaluations/import" and self.server.evaluations is not None:
            self.send(201,self.server.evaluations.save(self.body(MAX_REPORT),"import"))
        else:
            raise KeyError(path)

    def get(self, path, q):
        runs = self.server.runs
        if path in ASSETS:
            filename, mime = ASSETS[path]
            self.send(200,(ROOT/"console"/filename).read_bytes(),mime)
        elif path=="/api/session":
            self.send(200,{"token":self.server.token,"history":runs.history is not None})
        elif path=="/api/health":
            self.send(200,{"status":"ok"})
        elif path=="/api/runs":
            self.send(200,{"runs":runs.list()})
        elif path=="/api/monitor/events":
            if runs.history is None:
                self.send(503,{"error":"Live telemetry storage is unavailable."})
                return
            self.send(200,runs.history.monitor(integer(q("after","0"),2**53-1)))
        elif path=="/api/history":
            if runs.history is None:
                self.send(503,{"error":"History storage is unavailable."})
                return
            zone = q("tz","UTC")
            self.send(200,runs.history.list(q("search")[:180],q("status"),day(q("from"),zone=zone),day(q("to"),True,zone),
                                           q("tool"),q("sort"),integer(q("page","0"),999)))
        elif path=="/api/evaluations" or path.startswith("/api/evaluations/"):
            self.evaluation_route(path,q)
        else:
            self.run_route(path,q)

    def evaluation_route(self, path, q):
        store = self.server.evaluations
        if store is None:
            raise KeyError(path)
        if path=="/api/evaluations":
            if q("refresh")=="1":
                store.refresh(force=True)
            self.send(200,store.catalog())
            return
        parts = path.split("/")
        if len(parts) not in (4,5) or len(parts)==5 and parts[4]!="export":
            raise KeyError(path)
        report,data = store.get(parts[3])
        if len(parts)==4:
            self.send(200,dict(report,rows=decode(data,MAX_REPORT)))
        else:
            format = q("format")
            payload,mime = export_report(report,data,format)
            self.send(200,payload,mime,download=f"{parts[3]}-report.{format}")

    def run_route(self, path, q):
        parts = path.strip("/").split("/")
        if parts[:2]!=["api","runs"] or len(parts) not in (3,4):
            raise KeyError(path)
        run = self.server.runs.get(parts[2])
        action = parts[3] if len(parts)==4 else ""
        if not action:
            self.send(200,run.summary())
        elif action=="events":
            self.send(200,run.list_events(q("filter"),q("search").casefold()[:200],
                                          integer(q("offset","0"),12000),integer(q("limit","100"),250,1)))
        elif action=="event":
            index = integer(q("i"),12000,1)
            value = run.detail(index, associated=q("recorded")=="1")
            if q("workspace")=="1":
                value["workspace"] = run.reconstruct(index)
            self.send(200,value)
        elif action=="raw":
            self.send(200,run.data,download=f"{run.key}-trace.json")
        elif action=="audit":
            report = audit(run)
            format = q("format")
            if format:
                data,mime = audit_export(report,format)
                self.send(200,data.encode(),mime,download=f"{run.key}-audit.{format}")
            else:
                self.send(200,report)
        else:
            raise KeyError(path)


def main():
    parser = argparse.ArgumentParser(description="AgentBox local observability console")
    parser.add_argument("--port",type=int,default=8765)
    parser.add_argument("--host",choices=("127.0.0.1","localhost"),default="127.0.0.1")
    parser.add_argument("--trace",action="append",type=Path,default=[])
    parser.add_argument("--history-dir",type=Path)
    parser.add_argument("--evaluation",type=Path,default=ROOT/"redteam_results.json")
    args = parser.parse_args()
    if not 1<=args.port<=65535:
        parser.error("Port must be between 1 and 65535.")
    if len(args.trace)>12:
        parser.error("Load up to 12 startup traces.")
    try:
        history = History(args.history_dir)
    except (OSError, ValueError, sqlite3.Error):
        print("History unavailable. Trace import and analysis are still available.",file=sys.stderr)
        history = None
    runs = Runs(history)
    for trace in args.trace:
        try:
            if not trace.is_file():
                raise ValueError("Choose a regular trace file.")
            with trace.open("rb") as stream:
                runs.remember(make_trace(stream.read(MAX_TRACE+1),"Startup trace"))
        except (ValueError,OSError) as exc:
            parser.error(f"Startup trace unavailable. {exc}")
    try:
        with Console(("127.0.0.1",args.port),runs,Evaluations(args.evaluation,history)) as server:
            print(f"AgentBox Observability Console · http://127.0.0.1:{args.port}",flush=True)
            try:
                server.serve_forever(poll_interval=.2)
            except KeyboardInterrupt:
                pass
    except OSError:
        parser.exit(1,"Cannot bind the console port. Choose another with --port.\n")


if __name__=="__main__":
    main()

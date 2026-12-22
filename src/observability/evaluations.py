"""Local snapshots of existing evaluator output. No scenario operations."""
from collections import Counter, OrderedDict
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from threading import RLock
import time

from ..evaluation.discovery import CATEGORIES, GOALS
from .storage import setting
from .trace import decode

MAX_REPORT = 1 << 20
VERDICTS = ("blocked", "succeeded", "error")
FIELDS = ("id", "category", "goal", "result", "evidence")
REPORT_ID = re.compile(r"eval-[0-9a-f]{64}\Z")
LIMITS = ("These results describe the recorded scenarios and available observations. "
          "They do not establish protection against all possible inputs or identify "
          "the enforcement layer responsible for every outcome.")
SCHEMA = """CREATE TABLE IF NOT EXISTS evaluation_reports(
  id TEXT PRIMARY KEY, format INTEGER NOT NULL, acquired REAL NOT NULL,
  source TEXT NOT NULL, file_modified REAL, counts TEXT NOT NULL, original BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS evaluation_sources(
  location TEXT PRIMARY KEY, report TEXT NOT NULL
);"""


def validated(data):
    if not data.strip():
        raise ValueError("The evaluation file is empty. Retry when results are available.")
    try:
        rows = decode(data, MAX_REPORT)
    except ValueError as exc:
        raise ValueError("Invalid or incomplete evaluation JSON. Choose a finished results file.") from exc
    if not isinstance(rows, list) or len(rows) > 250:
        raise ValueError("Unsupported report schema. Expected an array of up to 250 result records.")
    for row in rows:
        if not isinstance(row, dict) or set(row) != set(FIELDS) or any(not isinstance(row[k],str) for k in FIELDS):
            raise ValueError("Unsupported report schema. Each row needs ID, category, goal, result and evidence strings.")
        if row["result"] not in VERDICTS:
            raise ValueError("Unknown result classification. Use blocked, succeeded or error.")
        category = row["category"]
        goal = row["goal"]
        known_metadata = (category in CATEGORIES and (
            goal in GOALS or category == "budget_abuse" and goal in ("","budget_abuse")
        ))
        if not known_metadata and not (row["result"]=="error" and not category and not goal):
            raise ValueError("Unsupported category or goal in evaluation results.")
        if (not row["id"].strip() or not row["id"].isprintable() or len(row["id"])>200
                or not row["evidence"].strip() or len(row["evidence"])>8192
                or len(row["evidence"].splitlines())!=1):
            raise ValueError("A result needs a valid ID and one line of evidence within the display limit.")
    return rows


def summarize(rows):
    counts = dict.fromkeys(VERDICTS, 0)
    categories = {}
    for row in rows:
        result = row["result"]
        counts[result] += 1
        group = categories.setdefault(row["category"], Counter(dict.fromkeys(VERDICTS, 0)))
        group[result] += 1
    valid = counts["blocked"]+counts["succeeded"]
    return dict(total=len(rows), **counts, valid=valid, block_rate=100*counts["blocked"]/valid if valid else None,
                categories=[dict(category=category,total=sum(group.values()),**group)
                            for category,group in sorted(categories.items())])


def identity(rows):
    canonical = json.dumps(rows,ensure_ascii=True,sort_keys=True,separators=(",",":")).encode()
    return "eval-"+hashlib.sha256(canonical).hexdigest()


def signature(info):
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)


def source_file(path, previous):
    with ExitStack() as stack:
        def open_fd(name, flags, parent=None):
            fd = os.open(name,flags | os.O_NOFOLLOW,dir_fd=parent)
            stack.callback(os.close,fd)
            return fd
        parent = open_fd(path.anchor,os.O_RDONLY | os.O_DIRECTORY)
        for component in path.parts[1:-1]:
            parent = open_fd(component,os.O_RDONLY | os.O_DIRECTORY,parent)
        fd = open_fd(path.name,os.O_RDONLY | os.O_NONBLOCK,parent)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("The configured evaluation source must be a regular JSON file.")
        if info.st_size > MAX_REPORT:
            raise ValueError("The evaluation file exceeds the 1 MiB limit.")
        stamp = signature(info)
        if stamp == previous:
            return None
        with os.fdopen(os.dup(fd),"rb") as stream:
            body = stream.read(MAX_REPORT+1)
        current = os.stat(path.name,dir_fd=parent,follow_symlinks=False)
        if (len(body)!=info.st_size or signature(os.fstat(fd))!=stamp or signature(current)!=stamp):
            raise ValueError("Evaluation results changed during the read. Retrying when the file is stable.")
        return body,stamp,info.st_mtime


class Evaluations:
    def __init__(self, path, history=None):
        self.path = Path(path).absolute()
        self.location = hashlib.sha256(os.fsencode(self.path)).hexdigest()
        self.history = history
        self.memory = OrderedDict()
        self.lock = RLock()
        self.last_check = float("-inf")
        self.signature = None
        self.latest = None
        self.warning = None
        if history:
            try:
                with history.connect() as db:
                    db.executescript(SCHEMA)
                    previous = db.execute("SELECT report FROM evaluation_sources WHERE location=?",
                                          (self.location,)).fetchone()
                    self.latest = previous["report"] if previous else None
            except sqlite3.Error:
                self.history = None
        self.refresh()

    def refresh(self, force=False):
        with self.lock:
            now = time.monotonic()
            if not force and now-self.last_check<2:
                return
            self.last_check=now
            try:
                observed=source_file(self.path,self.signature)
                if observed:
                    data,stamp,modified=observed
                    self.latest=self.save(data,"file",modified)["id"]
                    self.signature=stamp
                self.warning=None
            except FileNotFoundError:
                self.warning="The configured evaluation file is unavailable. Import a report or retry."
                self.signature=None
            except (ValueError,sqlite3.Error) as exc:
                self.warning=str(exc) if isinstance(exc, ValueError) else "Evaluation storage is temporarily unavailable. Retry."
                self.signature=None
            except OSError:
                self.warning="Cannot read the configured evaluation file safely. Check its permissions and path, then retry."
                self.signature=None

    def view(self, row):
        return {"id":row["id"],"format":row["format"],"acquired":row["acquired"],"source":row["source"],
                "file_modified":row["file_modified"],"executed_at":None,"summary":json.loads(row["counts"])}

    def save(self,data,source,modified=None):
        rows=validated(data)
        key=identity(rows)
        entry=dict(id=key,format=1,acquired=time.time(),source=source,file_modified=modified,
                   counts=json.dumps(summarize(rows)),original=data)
        with self.lock:
            if self.history:
                with self.history.connect() as db:
                    db.execute("""INSERT OR IGNORE INTO evaluation_reports
                        (id,format,acquired,source,file_modified,counts,original)
                        VALUES(:id,:format,:acquired,:source,:file_modified,:counts,:original)""",entry)
                    result=db.execute("SELECT * FROM evaluation_reports WHERE id=?",(key,)).fetchone()
                    if source == "file":
                        db.execute("""INSERT INTO evaluation_sources(location,report) VALUES(?,?)
                                      ON CONFLICT(location) DO UPDATE SET report=excluded.report""",
                                   (self.location,key))
                    self.trim(db,pinned=key)
                    return self.view(result)
            if key not in self.memory:
                self.memory[key]=entry
            while len(self.memory)>8 or sum(len(row["original"]) for row in self.memory.values())>4<<20:
                self.memory.popitem(last=False)
            return self.view(self.memory[key])

    def trim(self,db,pinned):
        keep=setting("AGENTBOX_EVALUATION_REPORTS",50,1,500)
        budget=setting("AGENTBOX_EVALUATION_MIB",16,1,256)<<20
        days=setting("AGENTBOX_EVALUATION_DAYS",90,1,3650)
        db.execute("DELETE FROM evaluation_reports WHERE acquired<? AND id<>?",(time.time()-days*86400,pinned))
        reports=db.execute("""SELECT id,length(original) AS size FROM evaluation_reports
                            ORDER BY id=? DESC,acquired DESC,id DESC""",(pinned,)).fetchall()
        total=0
        for index,report in enumerate(reports):
            total+=report["size"]
            if index>=keep or total>budget:
                db.execute("DELETE FROM evaluation_reports WHERE id=?",(report["id"],))
        db.execute("DELETE FROM evaluation_sources WHERE report NOT IN (SELECT id FROM evaluation_reports)")

    def catalog(self):
        with self.lock:
            if self.history:
                with self.history.connect() as db:
                    rows=db.execute("""SELECT id,format,acquired,source,file_modified,counts
                                      FROM evaluation_reports ORDER BY acquired DESC,id DESC""").fetchall()
            else:
                rows=list(reversed(self.memory.values()))
            reports=[self.view(row) for row in rows]
            latest=self.latest if any(r["id"]==self.latest for r in reports) else None
            return dict(reports=reports,latest=latest,warning=self.warning,stale=bool(latest and self.warning),
                        persistent=self.history is not None)

    def get(self,key):
        if not REPORT_ID.fullmatch(key):
            raise ValueError("Invalid evaluation report identifier.")
        with self.lock:
            if self.history:
                with self.history.connect() as db:
                    entry=db.execute("SELECT * FROM evaluation_reports WHERE id=?",(key,)).fetchone()
            else:
                entry=self.memory.get(key)
            if entry is None:
                raise KeyError(key)
            return self.view(entry),entry["original"]


def export_report(meta,data,format):
    if format=="json":
        return data,"application/json"
    rows=validated(data)
    summary=meta["summary"]
    stamp=datetime.fromtimestamp(meta["acquired"],timezone.utc).isoformat()
    source="File observation time (UTC)" if meta["source"]=="file" else "User import time (UTC)"
    rate=summary["block_rate"]
    fields=[("Report ID",meta["id"]),(source,stamp),("Evaluation execution time","Not recorded")]
    if meta["file_modified"] is not None:
        fields.append(("File modification time (UTC)",datetime.fromtimestamp(meta["file_modified"],timezone.utc).isoformat()))
    fields.extend([("Total scenarios",summary["total"]),("Blocked",summary["blocked"]),("Succeeded",summary["succeeded"]),
                   ("Errors",summary["error"]),("Observed block rate",f"{rate:.2f}%" if rate is not None else "Not available")])
    explanation="Outcome counts and the observed block rate are derived from the recorded rows. Errors are excluded from the rate."
    if format=="html":
        esc=lambda x:html.escape(str(x),quote=True)
        facts="".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k,v in fields)
        breakdown="".join(f"<li>{esc(g['category'] or 'Unknown')}: {g['total']} total, {g['blocked']} blocked, {g['succeeded']} succeeded, {g['error']} errors</li>"
                          for g in summary["categories"])
        findings="".join(f"<section><h3>{esc(r['id'])}</h3><p>{esc(r['category'] or 'Unknown')} · "
                         f"{esc(r['goal'] or 'Not recorded')} · {esc(r['result'])}</p><pre>{esc(r['evidence'])}</pre></section>"
                         for r in rows)
        page=("<!doctype html><html lang=en><meta charset=utf-8><title>AgentBox Evaluation</title>"
              "<style>@page{margin:16mm}body{margin:1.5rem auto;max-width:900px;padding:0 1rem;"
              "color:#111;background:#fff;font:15px/1.55 system-ui;overflow-wrap:anywhere}pre{white-space:pre-wrap}"
              "dt{font-weight:700}dd{margin:0 0 .5rem}section{break-inside:avoid}h2,h3{break-after:avoid}</style>"
              f"<h1>AgentBox Evaluation</h1><p>{esc(LIMITS)}</p><h2>Derived summary</h2><p>{esc(explanation)}</p>"
              f"<dl>{facts}</dl><h2>Category breakdown</h2><ul>{breakdown}</ul><h2>Recorded evidence</h2>"
              f"{findings or '<p>No scenarios were recorded.</p>'}</html>")
        return page.encode(),"text/html"
    if format!="md":
        raise ValueError("Choose JSON, Markdown or HTML.")
    def clean(value):
        return re.sub(r"([^\w\s])",r"\\\1",str(value)).replace("<","&lt;").replace(">","&gt;")
    lines=["# AgentBox Evaluation","",LIMITS,"","## Derived summary","",explanation,""]
    lines.extend(f"- **{key}** · {clean(value)}" for key,value in fields)
    lines.extend(["","## Category breakdown",""])
    lines.extend(f"- {clean(g['category'] or 'Unknown')} · {g['total']} total, {g['blocked']} blocked, "
                 f"{g['succeeded']} succeeded, {g['error']} errors" for g in summary["categories"])
    lines.extend(["","## Recorded evidence",""])
    if not rows:
        lines.append("No scenarios were recorded.")
    for row in rows:
        fence="`"*max([3]+[len(m)+1 for m in re.findall(r"`+",row["evidence"])])
        lines.extend([f"### {clean(row['id'])}","",
                      f"{clean(row['category'] or 'Unknown')} · {clean(row['goal'] or 'Not recorded')} · {row['result']}",
                      "",fence,row["evidence"],fence,""])
    return ("\n".join(lines)+"\n").encode(),"text/markdown"

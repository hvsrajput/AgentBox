"""Private, bounded SQLite history and a cursor-based live feed."""
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
import json
import os
import sqlite3
import stat
import time

from .termination import LABELS, termination_code, termination_label, termination_source

ROOT = Path(__file__).resolve().parents[2]
MAX_FEED = 3000
SCHEMA = """
CREATE TABLE IF NOT EXISTS executions(
 id TEXT PRIMARY KEY, task TEXT, pid INTEGER NOT NULL, started REAL NOT NULL,
 updated REAL NOT NULL, finished REAL, status TEXT NOT NULL, operation TEXT,
 calls INTEGER, max_calls INTEGER, blocked INTEGER NOT NULL DEFAULT 0,
 duration REAL, termination TEXT, cleanup TEXT, tools TEXT DEFAULT '[]', trace BLOB
);
CREATE TABLE IF NOT EXISTS events(
 cursor INTEGER PRIMARY KEY AUTOINCREMENT, run TEXT NOT NULL,
 payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS completed_order ON executions(finished DESC);
"""
NUMBER_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS run_numbers (
 number INTEGER PRIMARY KEY AUTOINCREMENT, run TEXT NOT NULL UNIQUE
);
CREATE TRIGGER IF NOT EXISTS assign_run_number AFTER INSERT ON executions
 BEGIN INSERT INTO run_numbers(run) VALUES(new.id); END;
CREATE TRIGGER IF NOT EXISTS remove_run_number AFTER DELETE ON executions
 BEGIN DELETE FROM run_numbers WHERE run=old.id; END;
INSERT INTO run_numbers(run) SELECT id FROM executions
 WHERE NOT EXISTS (SELECT 1 FROM run_numbers WHERE run=id) ORDER BY started,id;
COMMIT;
"""


def setting(key, default, minimum, maximum):
    try:
        return max(minimum, min(maximum, int(os.environ.get(key, default))))
    except ValueError:
        return default


class History:
    def __init__(self, directory=None):
        requested = Path(directory or os.getenv("AGENTBOX_HISTORY_DIR") or ROOT/".agentbox-observability").absolute()
        if requested.is_symlink() or requested.resolve().is_relative_to(ROOT/".runs"):
            raise ValueError("History requires a private directory outside AgentBox workspaces.")
        self.directory = requested
        requested.mkdir(mode=0o700, exist_ok=True)
        mode = requested.stat()
        if not stat.S_ISDIR(mode.st_mode) or mode.st_uid != os.getuid() or mode.st_mode & 0o077:
            raise ValueError("History directory must be owned by this user with mode 0700.")
        self.path = requested/"history.sqlite3"
        fd = os.open(self.path, os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("History database requires a private regular file.")
        finally:
            os.close(fd)
        for attempt in range(3):
            try:
                self.open_schema()
                break
            except sqlite3.OperationalError as exc:
                if attempt==2 or "locked" not in str(exc):
                    raise
                time.sleep(.05)

    @contextmanager
    def connect(self, wait=.35):
        conn = sqlite3.connect(self.path, timeout=wait)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def open_schema(self):
        with self.connect() as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            if mode != "wal":
                conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='run_numbers'").fetchone():
                conn.executescript(NUMBER_SCHEMA)

    def start(self, row):
        with self.connect() as conn:
            conn.execute("""INSERT INTO executions(id,task,pid,started,updated,status,max_calls)
                            VALUES(?,?,?,?,?,'running',?)""", row)

    def append(self, run, events, progress):
        with self.connect() as conn:
            conn.executemany("INSERT INTO events(run,payload) VALUES(?,?)",
                             ((run,json.dumps(event,ensure_ascii=True)) for event in events))
            conn.execute("""UPDATE executions SET updated=?,operation=?,calls=?,blocked=?,tools=?,cleanup=?,
                            task=COALESCE(?,task),max_calls=COALESCE(?,max_calls) WHERE id=?""", (*progress,run))
            conn.execute("DELETE FROM events WHERE cursor <= (SELECT COALESCE(MAX(cursor),0)-? FROM events)",
                         (MAX_FEED,))

    def finish(self, run, status, duration, termination, cleanup, trace, *, started=None):
        now = time.time()
        with self.connect() as conn:
            conn.execute("""UPDATE executions SET status=?,duration=?,termination=?,cleanup=?,
                            trace=?,started=COALESCE(?,started),updated=?,finished=? WHERE id=?""",
                         (status,duration,termination,cleanup,trace,started,now,now,run))
            self.prune(conn, now)

    def prune(self, conn, now):
        keep = setting("AGENTBOX_HISTORY_RUNS", 100, 1, 1000)
        max_bytes = setting("AGENTBOX_HISTORY_MIB", 64, 1, 512) << 20
        days = setting("AGENTBOX_HISTORY_DAYS", 30, 1, 3650)
        conn.execute("DELETE FROM executions WHERE finished < ?", (now-days*86400,))
        conn.execute("DELETE FROM executions WHERE finished IS NULL AND updated < ?", (now-86400,))
        rows = conn.execute("""SELECT id,length(trace) AS size FROM executions WHERE finished IS NOT NULL
                               ORDER BY finished DESC,id DESC""")
        used = 0
        for index,row in enumerate(rows.fetchall()):
            used += row["size"] or 0
            if index >= keep or used > max_bytes:
                conn.execute("DELETE FROM executions WHERE id=?", (row["id"],))

    def saved(self, run):
        with self.connect() as conn:
            return conn.execute("SELECT id,task,trace FROM executions WHERE id=? AND finished IS NOT NULL",
                                (run,)).fetchone()

    def delete(self, ids):
        with self.connect() as conn:
            for run in ids:
                deleted = conn.execute("DELETE FROM executions WHERE id=? AND finished IS NOT NULL", (run,))
                if deleted.rowcount:
                    conn.execute("DELETE FROM events WHERE run=?", (run,))

    @lru_cache(maxsize=128)
    def legacy_termination(self, run):
        saved = self.saved(run)
        if saved and saved["trace"]:
            try:
                trace = json.loads(saved["trace"])
                return termination_code(trace) if isinstance(trace, dict) else None
            except (ValueError, UnicodeError, RecursionError):
                pass
        return None

    def run_details(self, row, recover=True):
        result = dict(row)
        code = result["termination"]
        if code not in LABELS and recover and result["available"] and result["finished"] is not None:
            code = self.legacy_termination(result["id"])
        result.update(termination=termination_label(code), termination_code=code,
                      termination_source=termination_source(code))
        return result

    def list(self, query="", status="", since=None, until=None, tool="", sort="recent", page=0, size=20,
             recover=True):
        clauses = ["finished IS NOT NULL"]
        values = []
        if query:
            clauses.append("instr(lower(COALESCE(task,'')), ?) + instr(lower(id), ?) > 0")
            values.extend((query.lower(),query.lower()))
        if status:
            clauses.append("status=?")
            values.append(status)
        if since is not None:
            clauses.append("started>=?")
            values.append(since)
        if until is not None:
            clauses.append("started<?")
            values.append(until)
        if tool:
            clauses.append("EXISTS (SELECT 1 FROM json_each(tools) WHERE value=?)")
            values.append(tool)
        where = " AND ".join(clauses)
        order = {"recent":"started DESC", "oldest":"started ASC", "duration":"duration DESC"}.get(sort,"started DESC")
        with self.connect() as conn:
            total = conn.execute(f"SELECT count(*) FROM executions WHERE {where}", values).fetchone()[0]
            rows = conn.execute(f"""SELECT id,task,status,started,finished,duration,calls,max_calls,blocked,
                                    operation,termination,cleanup,tools,trace IS NOT NULL AS available,
                                    (SELECT number FROM run_numbers WHERE run=id) AS number
                                    FROM executions WHERE {where} ORDER BY {order},id LIMIT ? OFFSET ?""",
                                (*values,size,page*size)).fetchall()
        return dict(total=total,rows=[self.run_details(row,recover) for row in rows])

    def monitor(self, after):
        with self.connect() as conn:
            oldest, newest = conn.execute("SELECT MIN(cursor),MAX(cursor) FROM events").fetchone()
            gap = bool(after and oldest and after < oldest-1)
            events = conn.execute("SELECT cursor,run,payload FROM events WHERE cursor>? ORDER BY cursor LIMIT 300",
                                  (after,)).fetchall()
            agents = conn.execute("""SELECT id,task,pid,status,started,finished,updated,operation,calls,max_calls,
                                    blocked,termination,cleanup,trace IS NOT NULL AS available
                                    FROM executions ORDER BY finished IS NOT NULL,started DESC LIMIT 100""").fetchall()
        rows = []
        for agent in agents:
            row = self.run_details(agent)
            pid = row.pop("pid")
            if row["finished"] is None:
                try:
                    os.kill(pid, 0)
                except (ProcessLookupError, PermissionError, OverflowError):
                    row["status"] = "incomplete"
            rows.append(row)
        return dict(agents=rows, events=[dict(json.loads(e["payload"]), cursor=e["cursor"], run=e["run"])
                                       for e in events], gap=gap, newest=newest)

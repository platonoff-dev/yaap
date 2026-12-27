"""Single-writer durable mailboxes. Each transition is synchronous and transactional."""

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from .redact import Redactor

type Record = dict[str, Any]


def ident(prefix: str) -> str:
    return prefix + "-" + uuid.uuid4().hex[:16]


def encode(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class Store:
    def __init__(self, path: Path, scrub: Redactor):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(Path(__file__).with_name("schema.sql").read_text())
        self.scrub = scrub

    def rows(self, sql: str, *args: Any) -> list[Record]:
        return [dict(row) for row in self.db.execute(sql, args)]

    def agent(self, key: str) -> Record:
        rows = self.rows("SELECT * FROM agents WHERE id=?", key)
        if not rows:
            raise ValueError("unknown agent")
        return rows[0]

    def event(self, a: Record, kind: str, data: Any, turn: int | None = None):
        return self.db.execute(
            "INSERT INTO events(ts,run,agent,pod,turn,kind,data) VALUES(?,?,?,?,?,?,?)",
            (
                time.time(),
                a["run"],
                a["id"],
                a["pod"],
                turn,
                self.scrub.text(kind),
                encode(self.scrub(data)),
            ),
        ).lastrowid

    def query(self, run="", agent="", q="", after=0, limit=200, kind="", through=None):
        args: list[Any] = [int(after)]
        sql = "SELECT * FROM events WHERE seq>?"
        for col, val in (("run", run), ("agent", agent), ("kind", kind)):
            if val:
                sql += f" AND {col}=?"
                args.append(val)
        if through is not None:
            sql += " AND seq<=?"
            args.append(int(through))
        if q:
            sql += " AND seq IN (SELECT rowid FROM search WHERE search MATCH ?)"
            args.append('"' + q.replace('"', '""') + '"')
        # A count-only page can overflow the worker pipe on large stdout records.
        # Let one larger event through alone so the sequence cursor always advances.
        args.append(min(max(int(limit), 1), 1000))
        rows: list[Record] = []
        budget = 2 * 1024**2
        for record in self.db.execute(sql + " ORDER BY seq LIMIT ?", args):
            budget -= len(record["data"].encode()) + 256
            if budget < 0 and rows:
                break
            row = dict(record)
            row["data"] = json.loads(row["data"])
            rows.append(row)
        return rows

    def runs(self, failed=False):
        return self.rows(
            "SELECT * FROM runs "
            + (
                "WHERE EXISTS (SELECT 1 FROM events WHERE run=runs.id AND kind='error')"
                if failed
                else ""
            )
            + " ORDER BY created DESC LIMIT 200"
        )

    def team(self, run=""):
        return self.rows(
            "SELECT id,run,pod,parent,name,provider,state,wait_id FROM agents WHERE ?='' OR run=?",
            run,
            run,
        )

    def enqueue(self, a: Record, message: Record):
        if a["state"] == "removing":
            raise ValueError("agent is being removed")
        if not isinstance(message["text"], str) or not message["text"].strip():
            raise ValueError("message must be a nonempty string")
        if self.rows("SELECT id FROM runs WHERE id=? AND status='deleting'", a["run"]):
            raise ValueError("run is being retired")
        self.db.execute(
            "INSERT INTO inbox(agent,input) VALUES(?,?)", (a["id"], encode(self.scrub(message)))
        )
        if a["parent"] is None:
            self.db.execute(
                "UPDATE runs SET status='active' WHERE id=? AND status!='deleting'", (a["run"],)
            )

    def create(
        self,
        name,
        provider,
        program,
        prompt,
        parent=None,
        placement="new_pod",
        turn=None,
        extra=None,
    ):
        if placement not in ("new_pod", "same_pod") or (not parent and placement != "new_pod"):
            raise ValueError("bad placement")
        key = ident("a")
        run = parent["run"] if parent else ident("r")
        pod = parent["pod"] if placement == "same_pod" else ident("yaap")
        if not parent:
            self.db.execute("INSERT INTO runs VALUES(?,?,?,?)", (run, time.time(), "active", key))
        self.db.execute(
            "INSERT INTO agents(id,run,pod,parent,name,provider,program) VALUES(?,?,?,?,?,?,?)",
            (
                key,
                run,
                pod,
                parent["id"] if parent else None,
                self.scrub.text(name),
                provider,
                program,
            ),
        )
        a = self.agent(key)
        msg = {"source": parent["id"] if parent else "human", "text": prompt, **(extra or {})}
        self.event(
            parent or a,
            "spawn",
            {
                "child": key,
                "pod": pod,
                "name": name,
                "provider": provider,
                "placement": placement,
                "prompt": prompt,
            },
            turn,
        )
        self.enqueue(a, msg)
        return {"agent": key, "run": run, "pod": pod}

    def send(self, target, text, source=None, turn=None, result=False):
        a = self.agent(target)
        if source and source["run"] != a["run"]:
            raise ValueError("outside team")
        msg = {"source": source["id"] if source else "human", "target": target, "text": text}
        kind = ("result" if result else "message") if source else "chat"
        self.event(source or a, kind, msg, turn)
        self.enqueue(a, {**msg, "kind": kind})

    def answer(self, wait, text, *, ci=False):
        source, state = ("ci", "waiting_ci") if ci else ("human", "waiting")
        found = self.rows("SELECT * FROM agents WHERE wait_id=? AND state=?", wait, state)
        if not found:
            raise ValueError("unknown or already answered wait")
        a = found[0]
        self.db.execute("UPDATE agents SET state='idle',wait_id=NULL WHERE id=?", (a["id"],))
        msg = {"source": source, "text": text, "wait": wait, "kind": "reply"}
        self.event(a, source + "_reply", msg)
        self.enqueue(a, msg)

    def ready(self):
        return self.rows("""SELECT a.id FROM agents a JOIN runs r ON a.run=r.id
        WHERE a.state='idle' AND r.status!='deleting' AND EXISTS
        (SELECT 1 FROM inbox WHERE agent=a.id)""")

    def begin(self, key, info):
        a = self.agent(key)
        job = self.rows("SELECT * FROM inbox WHERE agent=? ORDER BY id LIMIT 1", key)[0]
        self.db.execute("UPDATE agents SET state='running' WHERE id=?", (key,))
        self.db.execute("UPDATE inbox SET started=? WHERE id=?", (time.time(), job["id"]))
        msg = json.loads(job["input"])
        self.event(a, "prompt", {"input": msg, **info}, job["id"])
        known = bool(
            self.rows("SELECT 1 FROM events WHERE agent=? AND kind='workspace' LIMIT 1", key)
        )
        return {
            **a,
            "checkpoint": json.loads(a["checkpoint"]),
            "input": msg,
            "turn": job["id"],
            "existing": known,
        }

    def finish(self, a, outcome, data):
        job = self.rows("SELECT started FROM inbox WHERE agent=? AND id=?", a["id"], a["turn"])
        if not job:
            return
        wait = ident("w") if outcome in ("ask_human", "wait_ci") else None
        state = {"ask_human": "waiting", "wait_ci": "waiting_ci", "error": "interrupted"}.get(
            outcome, "idle"
        )
        cp = data.get("checkpoint", a["checkpoint"])
        self.db.execute("DELETE FROM inbox WHERE id=?", (a["turn"],))
        self.db.execute(
            "UPDATE agents SET state=?,wait_id=?,checkpoint=? WHERE id=?",
            (state, wait, encode(self.scrub(cp)), a["id"]),
        )
        self.event(
            a,
            outcome,
            {**data, "wait": wait, "duration_ms": round((time.time() - job[0]["started"]) * 1000)},
            a["turn"],
        )
        if outcome == "error":
            self.db.execute(
                "UPDATE runs SET status='failed' WHERE id=? AND status!='deleting'", (a["run"],)
            )
        elif (
            outcome == "final"
            and not a["parent"]
            and not self.rows("SELECT 1 FROM inbox WHERE agent=?", a["id"])
        ):
            self.db.execute(
                "UPDATE runs SET status='completed' WHERE id=? AND status='active'", (a["run"],)
            )

    def recover(self):
        with self.db:
            for a in self.rows("""SELECT a.*,i.id AS turn FROM agents a JOIN inbox i ON a.id=i.agent
                               WHERE i.started IS NOT NULL"""):
                a["checkpoint"] = json.loads(a["checkpoint"])
                self.finish(
                    a,
                    "error",
                    {"message": "interrupted by hub restart, verify effects before resuming"},
                )

    def retire(self, run):
        self.db.execute("DELETE FROM agents WHERE run=?", (run,))
        self.db.execute("UPDATE runs SET status='retired' WHERE id=?", (run,))

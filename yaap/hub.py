"""Event-driven dispatch, RPC authorization and resource lifetime."""

import asyncio
import json
import time
from contextlib import suppress

from .redact import DeltaBuffer
from .store import Store, encode, ident
from .workspace import WorkspaceDriver, stop

PROGRAMS = {
    "echo",
    "head",
    "worker",
    "reviewer",
    "approval",
    "ci",
    "failure",
    "analyst",
    "release",
    "qa",
    "swarm",
    "candidate",
}


class CleanupError(RuntimeError):
    """Resource cleanup can be retried without re-running an agent."""


class Hub:
    def __init__(
        self,
        store: Store,
        driver: WorkspaceDriver,
        providers: dict,
        timeout=300,
        *,
        ci_enabled=False,
    ):
        self.store = store
        self.driver = driver
        self.providers = providers
        self.timeout = timeout
        self.ci_enabled = ci_enabled
        self.changed = asyncio.Event()
        self.active: dict[str, asyncio.Task] = {}
        self.closing = False
        self.retiring: set[str] = set()
        self.permissions: dict[str, tuple[dict, asyncio.Future]] = {}

    def notify(self):
        self.changed.set()
        self.changed = asyncio.Event()

    def dispatch(self):
        self.notify()
        if self.closing:
            return
        for row in self.store.ready():
            key = row["id"]
            if key not in self.active:
                self.active[key] = asyncio.create_task(self.turn(key))

    def spawn(
        self,
        *,
        prompt,
        name="head",
        provider="mock",
        program="echo",
        placement="new_pod",
        parent=None,
        revision=None,
        target_run=None,
        patch_seq=None,
    ):
        if program == "ci" and not self.ci_enabled:
            raise ValueError("CI callback is disabled")
        if provider not in self.providers or program not in PROGRAMS:
            raise ValueError("unknown provider or program")
        if not all(isinstance(s, str) and s.strip() for s in (name, prompt)):
            raise ValueError("expected name and prompt")
        if parent and len(self.store.team(parent["run"])) >= 32:
            raise ValueError("team limit reached")
        extra = {}
        if revision:
            if (
                placement != "same_pod"
                or len(revision) != 40
                or not all(c in "abcdef0123456789" for c in revision)
            ):
                raise ValueError("expected a full commit ID in same_pod")
            extra["revision"] = revision
        if program == "qa":
            if not parent or not patch_seq:
                raise ValueError("QA requires a patch reference from the team")
            extra["patch_seq"] = int(patch_seq)
        if program == "analyst":
            if not target_run:
                raise ValueError("analyst needs target_run")
            extra["target_run"] = target_run
            extra["through"] = self.store.db.execute(
                "SELECT max(seq) FROM events WHERE run=?", (target_run,)
            ).fetchone()[0]
            if not extra["through"]:
                raise ValueError("unknown analysis target")
        return self.store.create(
            name,
            provider,
            program,
            prompt,
            parent,
            placement,
            parent.get("turn") if parent else None,
            extra,
        )

    def rpc(self, a, method, args):
        store = self.store
        turn = a["turn"]
        if method == "event":
            if args["kind"] in {
                "spawn",
                "ask_human",
                "prompt",
                "human_reply",
                "wait_ci",
                "ci_reply",
                "final",
                "error",
                "result",
                "chat",
                "message",
            }:
                raise ValueError("reserved event")
            return store.event(a, args["kind"], args["data"], turn)
        if method in ("finish", "suspend"):
            outcome = args.pop("outcome")
            if method == "suspend" and outcome not in ("ask_human", "wait_ci"):
                raise ValueError("invalid suspension")
            if outcome == "wait_ci" and not self.ci_enabled:
                raise ValueError("CI callback is disabled")
            if outcome not in ("final", "yield", "ask_human", "wait_ci", "error"):
                raise ValueError("invalid outcome")
            store.finish(a, outcome, args)
            return None
        store.event(a, "rpc_call", {"method": method, "args": args}, turn)
        if method == "spawn":
            args.setdefault("provider", a["provider"])
            result = self.spawn(parent=a, **args)
        elif method in ("send", "report"):
            report = method == "report"
            target = a["parent"] if report else args["target"]
            store.send(target, args["text"], a, turn, report)
            result = {"queued": True}
        elif method == "team":
            result = store.team(a["run"])
        elif method in ("list_runs", "list_failed_runs"):
            result = store.runs(method == "list_failed_runs")
        elif method in ("search_transcripts", "get_run_trace"):
            result = store.query(**args)
        else:
            raise ValueError("unknown operation")
        # A trace result can contain previous trace reads. Store references to prevent recursion.
        audit = (
            {"events": [r["seq"] for r in result]}
            if method in ("get_run_trace", "search_transcripts")
            else result
        )
        store.event(a, "rpc_result", {"method": method, "result": audit}, turn)
        return result

    async def permission(self, job, request):
        """Only an operator can resolve a live, single-use permission request."""
        key = ident("p")
        info = {
            "id": key,
            "run": job["run"],
            "agent": job["id"],
            "turn": job["turn"],
            "request": self.store.scrub(request),
        }
        future = asyncio.get_running_loop().create_future()
        with self.store.db:
            self.store.event(job, "permission_request", info, job["turn"])
        self.permissions[key] = (info, future)
        self.notify()
        try:
            return await future
        finally:
            self.permissions.pop(key, None)

    def decide(self, key, decision):
        if decision not in ("allow_once", "cancel") or key not in self.permissions:
            raise ValueError("unknown permission or decision")
        info, future = self.permissions[key]
        if future.done():
            raise ValueError("permission already resolved")
        self.store.event(
            self.store.agent(info["agent"]),
            "operator_decision",
            {"id": key, "decision": decision},
            info["turn"],
        )
        future.set_result(decision)

    async def turn(self, key):
        store = self.store
        proc = None
        stderr = None
        job = None
        pending = DeltaBuffer()

        def flush():
            for event in pending.flush(store.scrub):
                self.rpc(job, "event", event)

        try:
            with store.db:
                a = store.agent(key)
                cfg = self.providers.get(a["provider"], {"auth": "unavailable"})
                job = store.begin(
                    key, {"provider": a["provider"], "model": cfg.get("model"), "auth": cfg["auth"]}
                )
            self.notify()
            suspended = False
            async with asyncio.timeout(self.timeout) as deadline:
                start = time.monotonic()
                if job["provider"] not in self.providers:
                    raise ValueError("provider profile no longer available")
                proc = await self.driver.start(job["pod"], cfg, existing=job["existing"])
                assert proc.stdin and proc.stdout and proc.stderr
                stderr = asyncio.create_task(proc.stderr.read())
                with store.db:
                    store.event(
                        job,
                        "started",
                        {"startup_ms": round((time.monotonic() - start) * 1000)},
                        job["turn"],
                    )
                payload = {
                    **job,
                    "runtime": {
                        "argv": cfg.get("argv"),
                        "ci_enabled": self.ci_enabled,
                        "auth_method": cfg.get("auth_method"),
                    },
                }
                proc.stdin.write(encode(payload).encode() + b"\n")
                await proc.stdin.drain()
                while line := await proc.stdout.readline():
                    msg = json.loads(line)
                    method = msg["method"]
                    reply: dict
                    if method == "permission":
                        with store.db:
                            flush()
                        decision = "cancel"
                        if not suspended and cfg.get("permissions") == "manual":
                            decision = await self.permission(job, msg["args"]["request"])
                        proc.stdin.write(encode({"result": decision}).encode() + b"\n")
                        await proc.stdin.drain()
                        continue
                    try:
                        with store.db:
                            if suspended and method not in ("event", "finish"):
                                raise ValueError("turn already suspended")
                            args = msg["args"]
                            if (
                                method == "event"
                                and args["kind"] in ("text", "thought")
                                and pending.append(args)
                            ):
                                reply = {"result": None}
                                part = args["data"]["packet"]["params"]["update"]["content"]["text"]
                                if (
                                    part.endswith("\n")
                                    or pending.size > 65536
                                    or len(pending.events) >= 1024
                                ):
                                    flush()
                            else:
                                if pending.events:
                                    flush()
                                reply = {"result": self.rpc(job, method, args)}
                    except (ValueError, KeyError, TypeError) as exc:
                        if method == "finish":
                            raise
                        reply = {"error": str(exc)}
                        with store.db:
                            store.event(job, "rpc_error", {"method": method, **reply}, job["turn"])
                    if method == "suspend" and "error" not in reply:
                        # Let the CLI flush final usage. A stalled provider must not hold the mailbox.
                        suspended = True
                        deadline.reschedule(asyncio.get_running_loop().time() + 2)
                    if method != "event":
                        self.dispatch()
                    else:
                        self.notify()
                    proc.stdin.write(encode(reply).encode() + b"\n")
                    await proc.stdin.drain()
                    if method == "finish":
                        return
                raise RuntimeError(
                    "worker disconnected: " + (await stderr).decode(errors="replace")
                )
        except (Exception, asyncio.CancelledError) as exc:
            if job:
                with store.db:
                    flush()
                    store.finish(job, "error", {"message": f"{type(exc).__name__}: {exc}"})
            else:
                raise
        finally:
            if proc:
                await stop(proc)
            if stderr:
                stderr.cancel()
                with suppress(asyncio.CancelledError):
                    await stderr
            self.active.pop(key, None)
            self.dispatch()

    def attach(self, parent, **options):
        a = self.store.agent(parent)
        if a["state"] == "removing" or not self.store.query(
            agent=parent, kind="workspace", limit=1
        ):
            raise ValueError("parent must have an active workspace")
        return self.spawn(parent=a, **options)

    async def remove(self, key):
        """Remove one leaf, retaining its team and immutable events."""
        store = self.store
        a = store.agent(key)
        run = a["run"]
        if run in self.retiring:
            raise ValueError("team cleanup already in progress")
        if not a["parent"] or store.rows("SELECT 1 FROM agents WHERE parent=?", key):
            raise ValueError("remove leaf agents only, or retire the whole run")
        if a["state"] not in ("idle", "removing", "interrupted") or store.rows(
            "SELECT 1 FROM inbox WHERE agent=?", key
        ):
            raise ValueError("cannot discard pending work")
        self.retiring.add(run)
        try:
            with store.db:
                store.db.execute("UPDATE agents SET state='removing' WHERE id=?", (key,))
            if task := self.active.get(key):
                await task
            shared = store.rows("SELECT 1 FROM agents WHERE pod=? AND id!=?", a["pod"], key)
            try:
                if shared:
                    await self.driver.remove_tree(a["pod"], key)
                else:
                    await self.driver.delete(a["pod"])
            except (RuntimeError, OSError) as exc:
                with store.db:
                    store.event(a, "cleanup_error", {"message": str(exc)})
                self.notify()
                raise CleanupError("remove failed, inspect cleanup_error and retry") from exc
            with store.db:
                store.event(a, "removed", {"shared": bool(shared)})
                store.db.execute("DELETE FROM agents WHERE id=?", (key,))
            self.notify()
        finally:
            self.retiring.discard(run)

    async def retire(self, run):
        if not isinstance(run, str) or not run or run in self.retiring:
            raise ValueError("invalid run or retirement in progress")
        self.retiring.add(run)
        try:
            await self._retire(run)
        finally:
            self.retiring.discard(run)

    async def _retire(self, run):
        team = self.store.team(run)
        if not team:
            raise ValueError("unknown or retired run")
        with self.store.db:
            self.store.db.execute("UPDATE runs SET status='deleting' WHERE id=?", (run,))
        pending = [self.active[a["id"]] for a in team if a["id"] in self.active]
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        failed = False
        for pod, owner in {a["pod"]: a for a in team}.items():
            try:
                await self.driver.delete(pod)
            except (RuntimeError, OSError) as exc:
                failed = True
                with self.store.db:
                    self.store.event(owner, "cleanup_error", {"message": str(exc)})
        if failed:
            self.notify()
            raise CleanupError("retirement incomplete, inspect cleanup_error and retry")
        with self.store.db:
            for a in team:
                self.store.event(a, "retired", {})
                self.active.pop(a["id"], None)
            self.store.retire(run)
        self.notify()

    async def start(self):
        self.store.recover()
        for row in self.store.rows("SELECT id FROM runs WHERE status='deleting'"):
            with suppress(CleanupError):
                await self.retire(row["id"])
        for row in self.store.rows("""SELECT a.id FROM agents a JOIN runs r ON r.id=a.run
                                    WHERE a.state='removing' AND r.status!='deleting'"""):
            with suppress(CleanupError):
                await self.remove(row["id"])
        self.dispatch()

    async def close(self):
        self.closing = True
        self.notify()
        pending = list(self.active.values())
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        self.store.db.close()

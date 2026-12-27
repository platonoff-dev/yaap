"""Authenticated operator API, ordered replay and live NDJSON streaming."""

import asyncio
import fcntl
import hmac
import json
import os
import secrets
import signal
from pathlib import Path

from aiohttp import web

from .hub import CleanupError, Hub
from .redact import Redactor
from .store import Store, encode
from .workspace import Kubernetes, Local, bundle


def application(hub: Hub, token: str, ci_token: str = ""):
    store = hub.store

    @web.middleware
    async def authenticate(request, handler):
        actual = request.headers.get("Authorization", "").encode()
        expected = ci_token if request.path == "/signal" else token
        if not expected or not hmac.compare_digest(actual, ("Bearer " + expected).encode()):
            raise web.HTTPUnauthorized()
        try:
            return await handler(request)
        except CleanupError as exc:
            raise web.HTTPServiceUnavailable(text=str(exc)) from exc
        except (TypeError, KeyError, ValueError) as exc:
            raise web.HTTPBadRequest(text=store.scrub.text(str(exc))) from exc

    app = web.Application(middlewares=[authenticate], handler_args={"handler_cancellation": True})

    async def get(request):
        path = request.path
        query = dict(request.query)
        if path == "/runs":
            return web.json_response(store.runs(query.get("failed") == "1"))
        if path == "/permissions":
            return web.json_response(
                [info for info, task in hub.permissions.values() if not task.done()]
            )
        if path == "/agents":
            return web.json_response(store.team(query.get("run", "")))
        if path == "/events":
            return web.json_response(store.query(**query))
        follow = query.pop("follow", "0") == "1"
        stream = web.StreamResponse(headers={"Content-Type": "application/x-ndjson"})
        rows = store.query(**query)
        await stream.prepare(request)
        rows = store.query(**query)
        while not hub.closing:
            for event in rows:
                await stream.write(encode(event).encode() + b"\n")
                query["after"] = str(event["seq"])
            if not rows:
                if not follow:
                    break
                await hub.changed.wait()
            rows = store.query(**query)
        return stream

    async def post(request):
        body = store.scrub(await request.json())
        if not isinstance(body, dict):
            raise ValueError("expected an object")
        result = {"ok": True}
        if request.path == "/retire":
            await hub.retire(body["run"])
        elif request.path == "/remove":
            await hub.remove(body["agent"])
        else:
            with store.db:
                if request.path == "/runs":
                    if "parent" in body:
                        raise ValueError("only agents can spawn children")
                    result = hub.spawn(**body)
                elif request.path == "/spawn":
                    result = hub.attach(**body)
                elif request.path == "/signal":
                    if set(body) != {"wait", "status"} or body["status"] not in (
                        "passed",
                        "failed",
                        "cancelled",
                    ):
                        raise ValueError("expected wait and CI status")
                    store.answer(body["wait"], body["status"], ci=True)
                elif request.path == "/decide":
                    hub.decide(body["id"], body["decision"])
                elif request.path == "/reply":
                    store.answer(body["wait"], body["text"])
                elif request.path == "/chat":
                    store.send(body["agent"], body["text"])
                elif request.path == "/resume":
                    a = store.agent(body["agent"])
                    if a["state"] != "interrupted":
                        raise ValueError("agent is not interrupted")
                    store.db.execute("UPDATE agents SET state='idle' WHERE id=?", (a["id"],))
                    store.send(a["id"], body["text"])
            hub.dispatch()
        return web.json_response(result)

    for path in ("runs", "agents", "events", "stream", "permissions"):
        app.router.add_get("/" + path, get)
    for path in (
        "runs",
        "chat",
        "reply",
        "retire",
        "resume",
        "signal",
        "spawn",
        "remove",
        "decide",
    ):
        app.router.add_post("/" + path, post)
    return app


async def serve(args):
    os.umask(0o077)
    state = Path(args.state).resolve()
    state.mkdir(parents=True, exist_ok=True)
    lock = (state / "hub.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    path = state / "token"
    if not path.exists():
        path.write_text(os.environ.get("YAAP_TOKEN") or secrets.token_urlsafe(32))
    token = path.read_text().strip()
    if len(token) < 24:
        raise ValueError("operator token too short")
    providers = json.loads(Path(args.providers).read_text()) if args.providers else {}
    providers["mock"] = {"auth": "none", "model": "scripted"}
    ci_token = os.environ.get("YAAP_CI_TOKEN", "")
    if ci_token and (len(ci_token) < 24 or ci_token == token):
        raise ValueError("use a separate CI token of at least 24 characters")
    redactions = [token, ci_token]
    for name, cfg in providers.items():
        if name != "mock" and (not isinstance(cfg.get("argv"), list) or not cfg["argv"]):
            raise ValueError("provider needs argv")
        cfg.setdefault("auth", "cli")
        if set(cfg.get("env", [])) & {"YAAP_TOKEN", "YAAP_CI_TOKEN", "KUBECONFIG"}:
            raise ValueError("control plane credentials cannot be forwarded")
        redactions.extend(
            os.environ[key] for key in cfg.get("env", []) if key not in ("HOME", "PATH")
        )
    store = Store(state / "hub.db", Redactor(redactions))
    scope = {
        "driver": args.driver,
        "namespace": args.namespace if args.driver == "k3s" else None,
        "repository": str(args.repo.resolve()) if args.repo else None,
    }
    profile = state / "workspace.json"
    if profile.exists() and json.loads(profile.read_text()) != scope and store.team():
        raise ValueError("retire live teams before changing workspace configuration")
    profile.write_text(encode(scope))
    payload = bundle(args.repo)
    driver = (
        Kubernetes(args.namespace, args.image, args.runtime_class, payload)
        if args.driver == "k3s"
        else Local(state, payload)
    )
    hub = Hub(store, driver, providers, args.timeout, ci_enabled=bool(ci_token))
    runner = web.AppRunner(
        application(hub, token, ci_token), shutdown_timeout=1, handler_cancellation=True
    )
    await hub.start()
    await runner.setup()
    site = web.TCPSite(runner, args.host, args.port)
    await site.start()
    address = runner.addresses[0]
    (state / "url").write_text(f"http://127.0.0.1:{address[1]}")
    print(f"yaap listening on {args.host}:{address[1]}", flush=True)
    shutdown = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, shutdown.set)
    try:
        await shutdown.wait()
    finally:
        await hub.close()
        await runner.cleanup()
        lock.close()

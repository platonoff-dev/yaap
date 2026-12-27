"""Standard library only. Runs inside a workspace as a zipapp."""

import asyncio
import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any, Protocol

from yaap.runtime import ACP, Mock


class AgentRuntimeAdapter(Protocol):
    async def run(self, job: dict, hub: "Channel") -> dict: ...


class Channel:
    def __init__(self, reader):
        self.reader = reader
        self.lock = asyncio.Lock()

    async def call(self, method: str, **args) -> Any:
        async with self.lock:
            print(json.dumps({"method": method, "args": args}), flush=True)
            reply = json.loads(await self.reader.readline())
            if "error" in reply:
                raise ValueError(reply["error"])
            return reply["result"]

    async def emit(self, kind, **data):
        return await self.call("event", kind=kind, data=data)

    async def tool(self, argv, *, cwd=None, check=True):
        start = time.monotonic()
        await self.emit("tool_call", argv=argv, cwd=str(cwd or Path.cwd()))
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=cwd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        out = stdout.decode(errors="replace")
        err = stderr.decode(errors="replace")
        await self.emit(
            "tool_result",
            argv=argv,
            stdout=out,
            stderr=err,
            code=proc.returncode,
            duration_ms=round((time.monotonic() - start) * 1000),
        )
        if proc.returncode and check:
            raise RuntimeError(f"{argv[0]} failed ({proc.returncode}): {err}")
        return out


async def prepare(job, hub):
    root = Path.cwd()
    repo = root / "repo"
    target = root / job["id"]
    if job["existing"] and not (target / ".git").is_file():
        raise RuntimeError("workspace worktree lost, refusing to recreate from a fresh snapshot")
    if not (repo / ".git").exists():
        await hub.tool(["git", "init", "-q", "-b", "main"], cwd=repo)
        await hub.tool(["git", "add", "-f", "."], cwd=repo)
        await hub.tool(["git", "commit", "--allow-empty", "-qm", "Workspace snapshot"], cwd=repo)
    if not target.exists():
        revision = job["input"].get("revision", "HEAD")
        await hub.tool(["git", "worktree", "add", "--detach", str(target), revision], cwd=repo)
    os.chdir(target)
    await hub.emit(
        "workspace",
        path=str(target),
        source=(root / "source.ref").read_text() if (root / "source.ref").is_file() else "fixture",
        revision=(await hub.tool(["git", "rev-parse", "HEAD"])).strip(),
    )


class HubPipe(asyncio.StreamReaderProtocol):
    def eof_received(self):
        # Each worker leads its own process group. Never leave tools behind after hub loss.
        if os.getpgrp() == os.getpid():
            os.killpg(os.getpid(), signal.SIGKILL)
        return super().eof_received()


async def main():
    reader = asyncio.StreamReader(limit=16 * 1024**2)
    await asyncio.get_running_loop().connect_read_pipe(lambda: HubPipe(reader), sys.stdin)
    job = json.loads(await reader.readline())
    hub = Channel(reader)

    async def run():
        try:
            os.environ.update(
                GIT_AUTHOR_NAME="yaap",
                GIT_AUTHOR_EMAIL="yaap@localhost",
                GIT_COMMITTER_NAME="yaap",
                GIT_COMMITTER_EMAIL="yaap@localhost",
            )
            await prepare(job, hub)
            adapter: AgentRuntimeAdapter = Mock() if job["provider"] == "mock" else ACP()
            result = await adapter.run(job, hub)
            await hub.call("finish", **result)
        except Exception as exc:
            await hub.call("finish", outcome="error", message=f"{type(exc).__name__}: {exc}")

    await run()

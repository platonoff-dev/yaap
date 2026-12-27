"""Provider adapters executed in the workspace."""

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from yaap import swarm
from yaap.analysis import Retrospective
from yaap.bridge import TOOLS


class Mock:
    """Deterministic turn programs. All decisions use the same channel as ACP tools."""

    async def run(self, job, hub):
        role = job["program"]
        msg = job["input"]
        text = msg["text"]
        cp = job["checkpoint"]
        if msg.get("kind") == "chat":
            result = "Direct reply: " + text
        elif role == "swarm":
            return await swarm.coordinate(job, hub)
        elif role == "candidate":
            return await swarm.candidate(job, hub)
        elif role in ("head", "release"):
            if not cp:
                child = await hub.call(
                    "spawn",
                    name="worker",
                    program="worker",
                    placement="new_pod",
                    prompt=text,
                    provider="mock",
                )
                return {"outcome": "yield", "checkpoint": child}
            if role == "release":
                if msg["source"] != cp["agent"]:
                    raise ValueError("unexpected handoff")
                if cp.get("phase") is None:
                    patch = await hub.call(
                        "get_run_trace", run=job["run"], agent=cp["agent"], kind="diff"
                    )
                    if len(patch) != 1:
                        raise ValueError("expected one reviewed patch")
                    qa = await hub.call(
                        "spawn",
                        name="qa",
                        program="qa",
                        provider="mock",
                        placement="new_pod",
                        prompt="Test the reviewed tree",
                        patch_seq=patch[0]["seq"],
                    )
                    return {"outcome": "yield", "checkpoint": {**qa, "phase": "qa", "review": text}}
                if cp["phase"] == "qa":
                    analyst = await hub.call(
                        "spawn",
                        name="retrospective",
                        program="analyst",
                        provider="mock",
                        placement="new_pod",
                        prompt="Analyze the release",
                        target_run=job["run"],
                    )
                    return {
                        "outcome": "yield",
                        "checkpoint": {
                            **analyst,
                            "phase": "analysis",
                            "review": cp["review"],
                            "qa": text,
                        },
                    }
                text = cp["review"] + "; " + cp["qa"] + "; " + text
            result = "Team complete: " + text
        elif role == "worker":
            if not cp:
                await hub.tool([sys.executable, "-m", "unittest", "-v"], check=False)
                path = Path("billing.py")
                original = path.read_text()
                path.write_text(original.replace("price + quantity", "price * quantity"))
                diff = await hub.tool(["git", "diff"])
                if not diff:
                    raise ValueError("expected the billing fixture")
                await hub.tool(["git", "commit", "-am", "Fix total for multiple units"])
                rev = (await hub.tool(["git", "rev-parse", "HEAD"])).strip()
                tree = (await hub.tool(["git", "rev-parse", "HEAD^{tree}"])).strip()
                await hub.emit("diff", patch=diff, tree=tree, revision=rev)
                child = await hub.call(
                    "spawn",
                    name="reviewer",
                    program="reviewer",
                    placement="same_pod",
                    prompt="Review this commit and test it",
                    revision=rev,
                    provider="mock",
                )
                return {"outcome": "yield", "checkpoint": child}
            result = "Worker: " + text
            await hub.call("report", text=result)
        elif role == "reviewer":
            diff = await hub.tool(["git", "show", "--format=", "HEAD"])
            if "+    return price * quantity" not in diff:
                raise ValueError("missing fix")
            await hub.tool([sys.executable, "-m", "unittest", "-v"])
            result = "Review passed at " + (await hub.tool(["git", "rev-parse", "HEAD"])).strip()
            await hub.call("report", text=result)
        elif role == "qa":
            seq = msg["patch_seq"]
            (patch,) = await hub.call(
                "get_run_trace", run=job["run"], after=seq - 1, through=seq, kind="diff"
            )
            with tempfile.TemporaryDirectory() as tmp:
                file = Path(tmp) / "review.patch"
                file.write_text(patch["data"]["patch"])
                await hub.tool(["git", "apply", "--index", str(file)])
            tree = (await hub.tool(["git", "write-tree"])).strip()
            if tree != patch["data"]["tree"]:
                raise ValueError("QA tree differs from reviewed tree")
            await hub.tool([sys.executable, "-m", "unittest", "-v"])
            await hub.emit("verified", patch_seq=seq, tree=tree)
            result = "QA passed for tree " + tree
            await hub.call("report", text=result)
        elif role == "ci":
            if not cp:
                return {"outcome": "wait_ci", "question": text, "checkpoint": {"requested": True}}
            result = "CI result: " + text
        elif role == "approval":
            if not cp:
                await hub.emit("step", name="prepare")
                return {
                    "outcome": "ask_human",
                    "question": "Approve the change?",
                    "checkpoint": {"prepared": True},
                }
            result = "Resumed after approval: " + text
        elif role == "failure":
            await hub.tool([sys.executable, "-c", "import sys; sys.exit('fixture failure')"])
            raise AssertionError
        elif role == "analyst":
            report = Retrospective(msg["target_run"])
            after = 0
            while batch := await hub.call(
                "get_run_trace", run=msg["target_run"], after=after, through=msg["through"]
            ):
                report.consume(batch)
                after = batch[-1]["seq"]
            summary = report.summarize()
            seq = await hub.emit("analysis", **summary)
            result = f"Retrospective at event {seq}, {len(summary['findings'])} findings"
            if job["parent"]:
                await hub.call("report", text=result)
        else:
            result = "Echo: " + text
        await hub.emit("text", text=result)
        return {"outcome": "final", "text": result}


class ACP:
    async def run(self, job, hub):
        cfg = job["runtime"]
        question = None
        wait_kind = None
        chunks: list[str] = []

        async def bridge(reader, writer):
            nonlocal question, wait_kind
            try:
                req = json.loads(await reader.readline())
                name = req["name"]
                args = req.get("arguments", {})
                if name not in TOOLS or not set(args) <= TOOLS[name][1].keys():
                    raise ValueError("unsupported tool or argument")
                if name in ("ask_human", "wait_ci"):
                    if wait_kind:
                        raise ValueError("one wait per turn")
                    if name == "wait_ci" and not cfg["ci_enabled"]:
                        raise ValueError("CI callback disabled")
                    if not isinstance(args.get("text"), str) or not args["text"].strip():
                        raise ValueError("missing wait description")
                    await hub.call(
                        "suspend",
                        outcome=name,
                        question=args["text"],
                        checkpoint={
                            "request": job["input"]["text"],
                            "response": "".join(chunks),
                            "question": args["text"],
                        },
                    )
                    wait_kind = name
                    question = args["text"]
                    result = "Question recorded. End the turn now."
                else:
                    result = await hub.call(name, **args)
                reply = {"result": result}
            except Exception as e:
                reply = {"error": str(e)}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
            writer.close()

        # Scope crash remnants to the Pod. The proc path fits Linux's Unix socket length limit.
        with tempfile.TemporaryDirectory(dir=Path.cwd().parent, prefix=".ipc-") as tmp:
            socket = f"/proc/{os.getpid()}/cwd/../{Path(tmp).name}/mcp"
            server = await asyncio.start_unix_server(bridge, socket)
            async with server:
                proc = await asyncio.create_subprocess_exec(
                    *cfg["argv"],
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    limit=16 * 1024**2,
                    env={**os.environ, "CLAUDE_AGENT_ACP_EXPERIMENTAL_V2": "0"},
                )
                stdin, stdout, err = proc.stdin, proc.stdout, proc.stderr
                assert stdin and stdout and err

                async def stderr():
                    while line := await err.readline():
                        await hub.emit("stderr", text=line.decode(errors="replace"))

                async def send(**msg):
                    stdin.write(json.dumps({"jsonrpc": "2.0", **msg}).encode() + b"\n")
                    await stdin.drain()

                async def rpc(i, method, **params):
                    await send(id=i, method=method, params=params)
                    while raw := await stdout.readline():
                        packet = json.loads(raw)
                        if "method" in packet:
                            update = packet.get("params", {}).get("update", {})
                            name = update.get("sessionUpdate", "notification")
                            kind = {
                                "agent_message_chunk": "text",
                                "agent_thought_chunk": "thought",
                                "usage_update": "usage",
                                "tool_call": "tool_call",
                                "tool_call_update": "tool_update",
                            }.get(name, "acp")
                            await hub.emit(kind, packet=packet, observed=time.time())
                            if kind in ("tool_call", "tool_update"):
                                for item in update.get("content") or []:
                                    if isinstance(item, dict) and item.get("type") == "diff":
                                        await hub.emit(
                                            "diff", toolCallId=update.get("toolCallId"), change=item
                                        )
                            if kind == "text":
                                chunks.append(update.get("content", {}).get("text", ""))
                            if "id" in packet:
                                if packet["method"] == "session/request_permission":
                                    request = packet["params"]
                                    choices = [
                                        option["optionId"]
                                        for option in request.get("options", [])
                                        if option.get("kind") == "allow_once"
                                        and option.get("optionId")
                                    ]
                                    answer = {"outcome": "cancelled"}
                                    if (
                                        len(choices) == 1
                                        and await hub.call("permission", request=request)
                                        == "allow_once"
                                    ):
                                        answer = {"outcome": "selected", "optionId": choices[0]}
                                    await send(id=packet["id"], result={"outcome": answer})
                                    await hub.emit("permission", decision=answer["outcome"])
                                else:
                                    await send(
                                        id=packet["id"],
                                        error={"code": -32601, "message": "unsupported"},
                                    )
                            continue
                        if packet.get("id") == i:
                            await hub.emit("acp_response", method=method, packet=packet)
                            if "error" in packet:
                                raise RuntimeError(str(packet["error"]))
                            return packet["result"]
                    raise RuntimeError("ACP stream closed")

                drain = asyncio.create_task(stderr())
                try:
                    init = await rpc(
                        1,
                        "initialize",
                        protocolVersion=1,
                        clientCapabilities={},
                        clientInfo={"name": "yaap", "version": "0.1"},
                    )
                    if init["protocolVersion"] != 1:
                        raise ValueError("requires ACP v1")
                    if method := cfg.get("auth_method"):
                        if method not in {item["id"] for item in init.get("authMethods", [])}:
                            raise RuntimeError("ACP auth method unavailable")
                        await rpc(4, "authenticate", methodId=method)
                    mcp = {
                        "name": "yaap",
                        "command": sys.executable,
                        "args": [
                            os.path.abspath(sys.argv[0]),
                            "mcp",
                            socket,
                            "ci" if cfg["ci_enabled"] else "basic",
                        ],
                        "env": [],
                    }
                    session = await rpc(2, "session/new", cwd=os.getcwd(), mcpServers=[mcp])
                    prompt = job["input"]["text"]
                    if job["checkpoint"]:
                        prompt = (
                            "Prior handoff: "
                            + json.dumps(job["checkpoint"])
                            + "\nNew message: "
                            + prompt
                        )
                    await hub.emit("provider_prompt", text=prompt)
                    response = await rpc(
                        3,
                        "session/prompt",
                        sessionId=session["sessionId"],
                        prompt=[{"type": "text", "text": prompt}],
                    )
                    if response["stopReason"] != "end_turn":
                        raise RuntimeError("ACP stop: " + response["stopReason"])
                finally:
                    if proc.returncode is None:
                        proc.terminate()
                    try:
                        await asyncio.wait_for(proc.wait(), 3)
                    except TimeoutError:
                        proc.kill()
                        await proc.wait()
                    await drain
        text = "".join(chunks)
        cp = {"request": job["input"]["text"], "response": text, "question": question}
        if question:
            return {"outcome": wait_kind, "question": question, "checkpoint": cp}
        return {"outcome": "final", "text": text, "checkpoint": cp}

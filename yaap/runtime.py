"""Provider adapters executed in the workspace."""

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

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
        elif role == "head":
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
                await hub.emit("diff", patch=diff)
                await hub.tool(["git", "commit", "-am", "Fix total for multiple units"])
                rev = (await hub.tool(["git", "rev-parse", "HEAD"])).strip()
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
            events = []
            after = 0
            while batch := await hub.call("get_run_trace", run=msg["target_run"], after=after):
                events.extend(batch)
                after = batch[-1]["seq"]
            errors = [e["data"]["message"] for e in events if e["kind"] == "error"]
            calls = [e["data"].get("argv") for e in events if e["kind"] == "tool_call"]
            summary = {
                "run": msg["target_run"],
                "tools": calls,
                "errors": errors,
                "agents": sorted({e["agent"] for e in events}),
                "diffs": [e["seq"] for e in events if e["kind"] == "diff"],
                "failed_tools": [
                    e["seq"] for e in events if e["kind"] == "tool_result" and e["data"].get("code")
                ],
            }
            await hub.emit("analysis", **summary)
            result = json.dumps(summary)
        else:
            result = "Echo: " + text
        await hub.emit("text", text=result)
        return {"outcome": "final", "text": result}


class ACP:
    async def run(self, job, hub):
        cfg = job["runtime"]
        question = None
        chunks = []

        async def bridge(reader, writer):
            nonlocal question
            try:
                req = json.loads(await reader.readline())
                name = req["name"]
                args = req.get("arguments", {})
                if name not in TOOLS or not set(args) <= TOOLS[name][1].keys():
                    raise ValueError("unsupported tool or argument")
                if name == "ask_human":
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

        with tempfile.TemporaryDirectory() as tmp:
            socket = tmp + "/mcp"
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
                            await hub.emit(kind, packet=packet)
                            if kind == "text":
                                chunks.append(update.get("content", {}).get("text", ""))
                            if "id" in packet:
                                if packet["method"] == "session/request_permission":
                                    await send(
                                        id=packet["id"],
                                        result={"outcome": {"outcome": "cancelled"}},
                                    )
                                    await hub.emit("permission", decision="cancelled")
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
                    mcp = {
                        "name": "yaap",
                        "command": sys.executable,
                        "args": [os.path.abspath(sys.argv[0]), "mcp", socket],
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
            return {"outcome": "ask_human", "question": question, "checkpoint": cp}
        return {"outcome": "final", "text": text, "checkpoint": cp}

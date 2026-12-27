"""A real stdio peer that drives the worker's MCP subprocess and injects failures."""

import json
import os
import subprocess
import sys
import time


def send(**fields):
    print(json.dumps({"jsonrpc": "2.0", **fields}), flush=True)


def update(name, **fields):
    send(
        method="session/update",
        params={"sessionId": "fixture", "update": {"sessionUpdate": name, **fields}},
    )


def mcp(name, /, **args):
    proc = subprocess.Popen(
        [spec["command"], *spec["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    with proc:
        for method, params in [
            ("initialize", {"protocolVersion": "2025-06-18"}),
            ("tools/list", {}),
            ("tools/call", {"name": name, "arguments": args}),
        ]:
            print(
                json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}),
                file=proc.stdin,
                flush=True,
            )
            result = json.loads(proc.stdout.readline())["result"]
            if method == "tools/list":
                assert name in [tool["name"] for tool in result["tools"]]
        assert not result["isError"], result
        return json.loads(result["content"][0]["text"])["result"]


assert "YAAP_TOKEN" not in os.environ and "YAAP_CI_TOKEN" not in os.environ
authenticated = False
for line in sys.stdin:
    packet = json.loads(line)
    method = packet["method"]
    params = packet["params"]
    if method == "initialize":
        send(
            id=packet["id"],
            result={
                "protocolVersion": 1,
                "agentCapabilities": {},
                "authMethods": [{"id": "api-key"}],
            },
        )
    elif method == "authenticate":
        assert params == {"methodId": "api-key"}
        authenticated = True
        print(os.environ["FAKE_PROVIDER_KEY"], file=sys.stderr, flush=True)
        send(id=packet["id"], result={})
    elif method == "session/new":
        if "FAKE_PROVIDER_KEY" in os.environ:
            assert authenticated
        assert params["cwd"] == os.getcwd()
        (spec,) = params["mcpServers"]
        send(id=packet["id"], result={"sessionId": "fixture"})
    elif method == "session/prompt":
        text = params["prompt"][0]["text"]
        update("tool_call", toolCallId="build", title="build", rawInput={"token": "fake-canary"})
        if text == "hang":
            update("tool_call", toolCallId="slow", title="slow", rawInput={"pid": os.getpid()})
            time.sleep(120)
        if text == "die":
            sys.exit(7)
        if text == "malformed":
            print("this is not json", flush=True)
            break
        print("Bearer fake-canary", file=sys.stderr, flush=True)
        update("agent_thought_chunk", content={"type": "text", "text": "public status"})
        update(
            "tool_call_update",
            toolCallId="build",
            status="completed",
            content=[{"type": "diff", "path": "src.py", "oldText": "foo", "newText": "bar"}],
            rawOutput={"stdout": "done", "stderr": "test", "exitCode": 0},
        )
        send(
            id=99,
            method="session/request_permission",
            params={
                "options": [
                    {"optionId": "yes", "kind": "allow_once"},
                    {"optionId": "forever", "kind": "allow_always"},
                ],
                "toolCall": {"title": "Fixture read", "rawInput": {"apiKey": "fake-canary"}},
            },
        )
        outcome = json.loads(sys.stdin.readline())["result"]["outcome"]
        if text == "manual":
            assert outcome == {"outcome": "selected", "optionId": "yes"}
        else:
            assert outcome["outcome"] == "cancelled"
        assert mcp("team")
        assert mcp("list_runs")
        if text in ("ask", "ask-hang"):
            mcp("ask_human", text="Ship?")
            if text == "ask-hang":
                time.sleep(120)
        elif text == "ci":
            mcp("wait_ci", text="Build?")
        elif text == "spawn":
            mcp("spawn", name="helper", prompt="do work", provider="mock", placement="same_pod")
        elif "New message:" in text:
            assert ("Ship?" in text and "yes" in text) or ("Build?" in text and "passed" in text)
        if text == "split":
            for part in ("first sk-pro", "j-abcde", "canaryxyz last"):
                update("agent_message_chunk", content={"type": "text", "text": part})
        else:
            update("agent_message_chunk", content={"type": "text", "text": "OK"})
        update("usage_update", size=100, used=40, cost={"amount": 0.01, "currency": "USD"})
        send(id=packet["id"], result={"stopReason": "end_turn"})

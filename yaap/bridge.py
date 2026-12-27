"""MCP stdio server scoped to a single live ACP turn."""

import json
import socket
import sys

TOOLS = {
    "team": ("List agents in this team", {}),
    "spawn": (
        "Start a child in a new_pod or same_pod worktree. End this turn to await its result.",
        {"name": "string", "prompt": "string", "placement": "string", "provider": "string"},
    ),
    "send": ("Wake a teammate with a message", {"target": "string", "text": "string"}),
    "report": ("Report a result to the parent", {"text": "string"}),
    "wait_ci": ("Request a CI status callback and end this turn.", {"text": "string"}),
    "ask_human": (
        "Save a question and end this turn. The reply starts another turn.",
        {"text": "string"},
    ),
    "list_runs": ("List runs", {}),
    "list_failed_runs": ("List runs with errors", {}),
    "search_transcripts": ("Full text search over redacted events", {"q": "string"}),
    "get_run_trace": (
        "Read a run ordered by seq. Pass after to continue.",
        {"run": "string", "after": "integer"},
    ),
}


def serve(address):
    for line in sys.stdin:
        msg = json.loads(line)
        if "id" not in msg:
            continue
        reply = {"jsonrpc": "2.0", "id": msg["id"]}
        method = msg["method"]
        if method == "initialize":
            reply["result"] = {
                "protocolVersion": msg["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "yaap", "version": "0.1"},
            }
        elif method == "tools/list":
            reply["result"] = {
                "tools": [
                    {
                        "name": name,
                        "description": desc,
                        "inputSchema": {
                            "type": "object",
                            "properties": {k: {"type": v} for k, v in fields.items()},
                            "required": [k for k in fields if k not in ("after", "provider")],
                        },
                    }
                    for name, (desc, fields) in TOOLS.items()
                    if name != "wait_ci" or sys.argv[-1] == "ci"
                ]
            }
        elif method == "tools/call":
            with socket.socket(socket.AF_UNIX) as client:
                client.connect(address)
                client.sendall(json.dumps(msg["params"]).encode() + b"\n")
                data = json.loads(client.makefile("rb").readline())
            reply["result"] = {
                "content": [{"type": "text", "text": json.dumps(data)}],
                "isError": "error" in data,
            }
        elif method == "ping":
            reply["result"] = {}
        else:
            reply["error"] = {"code": -32601, "message": "unknown method"}
        print(json.dumps(reply), flush=True)

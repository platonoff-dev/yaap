"""ACP v1 smoke. No message content logged. --prompt spends a real turn."""

import argparse
import collections
import json
import os
import signal
import subprocess
import tempfile
import time

import psutil


def rss(p):
    process = psutil.Process(p.pid)
    return (
        sum(
            c.memory_info().rss
            for c in [process, *process.children(recursive=True)]
            if c.is_running()
        )
        // 2**20
    )


def probe(cmd, prompt, login):
    updates = collections.Counter()
    with tempfile.TemporaryDirectory() as home:
        env = {
            "PATH": os.environ["PATH"],
            "HOME": os.environ["HOME"] if login else home,
            "CLAUDE_AGENT_ACP_EXPERIMENTAL_V2": "0",
            "LANG": "C.UTF-8",
        }
        start = time.monotonic()
        p = subprocess.Popen(
            cmd,
            cwd=home,
            env=env,
            start_new_session=True,
            text=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )

        def send(obj):
            p.stdin.write(json.dumps({"jsonrpc": "2.0", **obj}) + "\n")
            p.stdin.flush()

        def call(i, method, **params):
            send({"id": i, "method": method, "params": params})
            for line in p.stdout:
                msg = json.loads(line)
                if "method" in msg:
                    updates[
                        msg.get("params", {})
                        .get("update", {})
                        .get("sessionUpdate", msg["method"])
                    ] += 1
                    if "id" in msg:
                        send(
                            {
                                "id": msg["id"],
                                "error": {"code": -32601, "message": "unsupported"},
                            }
                        )
                elif msg.get("id") == i:
                    print(
                        cmd[0],
                        method,
                        round(1000 * (time.monotonic() - start)),
                        "ms",
                        rss(p),
                        "MiB",
                        end=" ",
                    )
                    if "error" in msg:
                        print("error", msg["error"]["code"])
                        raise ChildProcessError
                    result = msg["result"]
                    print(
                        result.get("protocolVersion", ""),
                        [m["id"] for m in result.get("authMethods", [])],
                        result.get("stopReason", ""),
                    )
                    return result
            raise EOFError

        try:
            signal.alarm(60)
            call(
                1,
                "initialize",
                protocolVersion=1,
                clientCapabilities={},
                clientInfo={"name": "yaap-spike", "version": "0"},
            )
            for i in range(2, 4):
                session = call(i, "session/new", cwd=home, mcpServers=[])
                if i == 2 and prompt:
                    call(
                        4,
                        "session/prompt",
                        sessionId=session["sessionId"],
                        prompt=[
                            {
                                "type": "text",
                                "text": "Reply with just OK. Do not use tools.",
                            }
                        ],
                    )
        except (ChildProcessError, EOFError, TimeoutError, ValueError) as e:
            print(cmd[0], type(e).__name__)
        finally:
            signal.alarm(0)
            print(cmd[0], dict(updates))
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(p.pid, sig)
                    p.wait(2)
                except (ProcessLookupError, subprocess.TimeoutExpired):
                    pass


def timeout(*args):
    raise TimeoutError


if __name__ == "__main__":
    signal.signal(signal.SIGALRM, timeout)
    parser = argparse.ArgumentParser()
    parser.add_argument("--login", action="store_true")
    parser.add_argument("--prompt", action="store_true")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    probe(args.command, args.prompt, args.login)

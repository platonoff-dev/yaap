"""Disposable dummy keys. Run via docker run --rm -i --network none yaap-worker:dev python3 - <spikes/key_handshake.py."""

import json
import os
import secrets
import signal
import subprocess
import tempfile


def limit(*args):
    raise TimeoutError


def probe(cmd, key, method):
    with tempfile.TemporaryDirectory() as home:
        env = dict(os.environ, HOME=home, CLAUDE_AGENT_ACP_EXPERIMENTAL_V2="0")
        env[key] = "dummy-" + secrets.token_urlsafe(32)
        p = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=home,
            text=True,
            env=env,
            start_new_session=True,
        )

        def rpc(i, name, **params):
            print(
                json.dumps({"jsonrpc": "2.0", "id": i, "method": name, "params": params}),
                file=p.stdin,
                flush=True,
            )
            for line in p.stdout:
                d = json.loads(line)
                if d.get("id") == i and not d.get("method"):
                    print(
                        cmd[0],
                        name,
                        d.get("error", {}).get("code", "OK"),
                        [x["id"] for x in d.get("result", {}).get("authMethods", [])],
                        flush=True,
                    )
                    return "error" not in d
            raise EOFError

        try:
            signal.alarm(35)
            rpc(
                1,
                "initialize",
                protocolVersion=1,
                clientCapabilities={},
                clientInfo={"name": "yaap", "version": "0.1"},
            )
            if method:
                assert rpc(4, "authenticate", methodId=method)
            assert rpc(2, "session/new", mcpServers=[], cwd=home)
        finally:
            signal.alarm(0)
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()


if __name__ == "__main__":
    signal.signal(signal.SIGALRM, limit)
    for cmd, key, method in [
        (["codex-acp"], "CODEX_API_KEY", "api-key"),
        (["claude-agent-acp"], "ANTHROPIC_API_KEY", None),
        (["gemini", "--acp"], "GEMINI_API_KEY", None),
        (["opencode", "acp"], "OPENAI_API_KEY", None),
    ]:
        probe(cmd, key, method)

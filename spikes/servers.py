"""Measure cold process launch to TCP connect, then RSS at +1s. Use a disposable host."""

import os
import signal
import socket
import subprocess
import tempfile
import time

from acp import rss


def run(cmd):
    with tempfile.TemporaryDirectory() as root, socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        host, port = s.getsockname()
        s.close()
        env = {
            "HOME": root,
            "PATH": os.environ["PATH"],
            "PASEO_RELAY_ENABLED": "false",
            "PASEO_LISTEN": f"{host}:{port}",
            "PASEO_PORT": str(port),
            "LANG": "C.UTF-8",
        }
        if "T3CODE_HOME" in os.environ:
            env["T3CODE_HOME"] = os.environ["T3CODE_HOME"]
        start = time.monotonic()
        p = subprocess.Popen(
            cmd.format(port=port).split(),
            cwd=root,
            env=env,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            while time.monotonic() - start < 15 and p.poll() is None:
                try:
                    socket.create_connection((host, port), timeout=0.1).close()
                    print(cmd, round((time.monotonic() - start) * 1000), "ms", end=" ")
                    time.sleep(1)
                    print(rss(p), "MiB")
                    return
                except OSError:
                    time.sleep(0.02)
            print(cmd, "unavailable", p.poll())
        finally:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(p.pid, sig)
                    p.wait(2)
                except (ProcessLookupError, subprocess.TimeoutExpired):
                    pass


for command in [
    "sandbox-agent server --no-token --no-telemetry -p {port}",
    "opencode serve --port {port} --hostname 127.0.0.1",
    "agentapi server --port {port} --type custom -- cat",
    "paseo daemon run",
    "t3 serve --host 127.0.0.1 --port {port} --no-browser",
]:
    run(command)

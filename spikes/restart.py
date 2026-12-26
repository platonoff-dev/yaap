"""Kill waiting clients. Compare a durable JetStream consumer with a SQLite inbox."""

import asyncio
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import nats


async def worker(kind, addr):
    if kind == "sqlite":
        with sqlite3.connect("wait.db") as db:
            db.executescript(
                "CREATE TABLE waits(key PRIMARY KEY, answer); INSERT INTO waits VALUES('Q',NULL);"
            )
    else:
        nc = await nats.connect(addr)
        js = nc.jetstream()
        await js.add_stream(name="ASK", subjects=["human"])
        await js.pull_subscribe("human", durable="Q")
    print("waiting", flush=True)
    await asyncio.Event().wait()


async def exercise(kind, addr):
    child = await asyncio.create_subprocess_exec(
        sys.executable, __file__, kind, addr, stdout=subprocess.PIPE
    )
    assert await child.stdout.readline() == b"waiting\n"
    os.kill(child.pid, signal.SIGKILL)
    await child.wait()
    start = time.perf_counter()
    if kind == "sqlite":
        with sqlite3.connect("wait.db") as db:
            assert (
                db.execute(
                    "UPDATE waits SET answer='yes' WHERE key='Q' AND answer IS NULL"
                ).rowcount
                == 1
            )
            assert (
                db.execute(
                    "UPDATE waits SET answer='no' WHERE key='Q' AND answer IS NULL"
                ).rowcount
                == 0
            )
            assert db.execute("SELECT answer FROM waits").fetchone() == ("yes",)
    else:
        nc = await nats.connect(addr)
        js = nc.jetstream()
        await js.publish("human", b"yes")
        sub = await js.pull_subscribe("human", durable="Q")
        (msg,) = await sub.fetch(1, timeout=2)
        assert msg.data == b"yes"
        await msg.ack_sync()
        await nc.close()
    print(kind, "recover+answer ms", round((time.perf_counter() - start) * 1000, 2))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        asyncio.run(worker(*sys.argv[1:]))
    else:
        file = Path(__file__).resolve()
        __file__ = str(file)
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            server = subprocess.Popen(
                ["nats-server", "-a", "127.0.0.1", "-p", str(port), "-js", "-sd", tmp],
                stderr=subprocess.DEVNULL,
            )
            try:
                for name in ("sqlite", "nats"):
                    asyncio.run(exercise(name, f"nats://127.0.0.1:{port}"))
            finally:
                server.terminate()
                server.wait()

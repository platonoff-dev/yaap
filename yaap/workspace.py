"""Workspace provisioning and process transport. No agent receives kubeconfig."""

import asyncio
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from typing import Protocol

FIXTURE = {
    "billing.py": "def total(price, quantity):\n    return price + quantity\n",
    "orders.py": """from billing import total


def checkout(lines, shipping=0):
    return sum(total(price, units) for price, units in lines) + shipping
""",
    "test_orders.py": """import unittest
from orders import checkout


class CheckoutTest(unittest.TestCase):
    def test_mixed_cart(self):
        self.assertEqual(checkout([(7, 3), (5, 0), (3, 1)], shipping=2), 26)

    def test_empty_cart(self):
        self.assertEqual(checkout([]), 0)
""",
    "test_billing.py": """import unittest
from billing import total

class TestBilling(unittest.TestCase):
    def test_quantity(self):
        self.assertEqual(total(7, 3), 21)
""",
}
ENTRY = """import asyncio, sys, os
from yaap import bridge,worker
if sys.argv[1:] and sys.argv[1]=='mcp':
    bridge.serve(sys.argv[2])
else:
    if os.getpid()!=os.getpgrp():
        os.setsid()
    asyncio.run(worker.main())
"""
INSTALL = """import sys,tarfile,os
with tarfile.open(fileobj=sys.stdin.buffer,mode='r|gz') as archive:
    archive.extractall(filter='data')
os.makedirs('repo', exist_ok=True)
"""


REMOVE_TREE = """import pathlib, subprocess, sys
path = pathlib.Path.cwd() / sys.argv[1]
if path.exists() or (pathlib.Path("repo/.git/worktrees") / path.name).exists():
    subprocess.run(["git","-C","repo","worktree","remove","--force",str(path)],check=True)
"""


def snapshot(repo: Path | None, state: Path, scope: dict, active: bool) -> bytes:
    """Keep a single committed source for all live teams under this state directory."""
    profile = state / "workspace.json"
    saved = json.loads(profile.read_text()) if active and profile.exists() else {}
    revision = saved.pop("revision", None)
    if saved and saved != scope:
        raise ValueError("retire live teams before changing workspace configuration")
    if repo and not revision:
        revision = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "--verify", "HEAD^{commit}"], text=True
        ).strip()
    payload = bundle(repo, revision)
    temp = state / "workspace.tmp"
    temp.write_text(json.dumps({**scope, "revision": revision}))
    temp.replace(profile)
    return payload


def bundle(repo: Path | None, revision: str | None = None) -> bytes:
    app = io.BytesIO()
    with zipfile.ZipFile(app, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("__main__.py", ENTRY)
        for file in (
            "__init__.py",
            "worker.py",
            "runtime.py",
            "bridge.py",
            "analysis.py",
            "swarm.py",
        ):
            z.write(Path(__file__).with_name(file), "yaap/" + file)
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:

        def add(name, content):
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))

        add("worker.pyz", app.getvalue())
        if repo:
            add("source.ref", (revision or "HEAD").encode())
            data = subprocess.check_output(
                ["git", "-C", str(repo), "archive", "--prefix=repo/", revision or "HEAD"]
            )
            with tarfile.open(fileobj=io.BytesIO(data)) as src:
                for member in src:
                    tar.addfile(member, src.extractfile(member) if member.isfile() else None)
        else:
            for name, text in FIXTURE.items():
                add("repo/" + name, text.encode())
    return out.getvalue()


class WorkspaceDriver(Protocol):
    async def start(self, pod: str, cfg: dict, *, existing: bool) -> asyncio.subprocess.Process: ...
    async def remove_tree(self, pod: str, agent: str) -> None: ...
    async def delete(self, pod: str) -> None: ...


async def launch(*args, **kw):
    return await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=16 * 1024**2,
        start_new_session=True,
        **kw,
    )


async def stop(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    await proc.wait()


async def command(*args, data=None, **kw):
    proc = await launch(*args, **kw)
    try:
        out, err = await proc.communicate(data)
        if proc.returncode:
            raise RuntimeError(err.decode(errors="replace"))
        return out
    finally:
        if proc.returncode is None:
            await stop(proc)


class Local:
    def __init__(self, state: Path, payload: bytes):
        self.base = state / "pods"
        self.base.mkdir(exist_ok=True)
        self.payload = payload

    async def start(self, pod, cfg, *, existing=False):
        path = self.base / pod
        if existing and not (path / "repo" / ".git").is_dir():
            raise RuntimeError("workspace lost, refusing to recreate from a fresh snapshot")
        if not path.is_dir():
            stage = self.base / (pod + ".tmp")
            if stage.exists():
                shutil.rmtree(stage)
            stage.mkdir()
            await command(sys.executable, "-I", "-c", INSTALL, data=self.payload, cwd=stage)
            stage.rename(path)
        env = {"HOME": str(path), "PATH": os.environ["PATH"], "LANG": "C.UTF-8"}
        for key in cfg.get("env", []):
            env[key] = os.environ[key]
        return await launch(sys.executable, "-I", str(path / "worker.pyz"), env=env, cwd=path)

    async def remove_tree(self, pod, agent):
        path = self.base / pod
        await command(
            sys.executable,
            "-I",
            "-c",
            REMOVE_TREE,
            agent,
            cwd=path,
            env={"HOME": str(path), "PATH": os.environ["PATH"]},
        )

    async def delete(self, pod):
        for name in (pod, pod + ".tmp"):
            path = self.base / name
            if path.exists():
                await asyncio.to_thread(shutil.rmtree, path)


class Kubernetes:
    def __init__(self, namespace, image, runtime_class, payload):
        self.k = ["kubectl", "-n", namespace]
        self.image = image
        self.runtime_class = runtime_class
        self.payload = payload
        self.ready: set[str] = set()

    def manifest(self, pod):
        spec = {
            "automountServiceAccountToken": False,
            "restartPolicy": "Never",
            "terminationGracePeriodSeconds": 1,
            "enableServiceLinks": False,
            "securityContext": {
                "runAsNonRoot": True,
                "runAsUser": 1000,
                "runAsGroup": 1000,
                "fsGroup": 1000,
                "seccompProfile": {"type": "RuntimeDefault"},
            },
            "containers": [
                {
                    "name": "workspace",
                    "image": self.image,
                    "workingDir": "/work",
                    "command": ["sleep", "infinity"],
                    "env": [{"name": "HOME", "value": "/work"}],
                    "securityContext": {
                        "allowPrivilegeEscalation": False,
                        "capabilities": {"drop": ["ALL"]},
                    },
                    "resources": {
                        "requests": {"cpu": "100m", "memory": "128Mi"},
                        "limits": {"cpu": "2", "memory": "2Gi"},
                    },
                    "volumeMounts": [{"name": "work", "mountPath": "/work"}],
                }
            ],
            "volumes": [{"name": "work", "emptyDir": {"sizeLimit": "4Gi"}}],
        }
        if self.runtime_class:
            spec["runtimeClassName"] = self.runtime_class
        return {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {
                "name": pod,
                "labels": {"app.kubernetes.io/name": "yaap-worker", "yaap.dev/id": pod},
            },
            "spec": spec,
        }

    async def start(self, pod, cfg, *, existing=False):
        if cfg.get("env"):
            raise ValueError("hub environment forwarding is local only")
        if pod not in self.ready:
            metadata = await command(*self.k, "get", "pod", pod, "-o", "json", "--ignore-not-found")
            if existing and not metadata:
                raise RuntimeError("workspace pod lost, refusing to recreate from a fresh snapshot")
            if not metadata:
                await command(
                    *self.k, "create", "-f", "-", data=json.dumps(self.manifest(pod)).encode()
                )
            elif json.loads(metadata)["metadata"].get("labels", {}).get("yaap.dev/id") != pod:
                raise ValueError("unmanaged pod")
            await command(*self.k, "wait", "pod/" + pod, "--for=condition=Ready", "--timeout=180s")
            await command(
                *self.k,
                "exec",
                "-i",
                pod,
                "--",
                "python3",
                "-I",
                "-c",
                "from pathlib import Path\nif Path('repo/.git').exists(): quit()\n" + INSTALL,
                data=self.payload,
            )
            self.ready.add(pod)
        return await launch(*self.k, "exec", "-i", pod, "--", "python3", "-I", "/work/worker.pyz")

    async def remove_tree(self, pod, agent):
        await command(*self.k, "exec", pod, "--", "python3", "-I", "-c", REMOVE_TREE, agent)

    async def delete(self, pod):
        await command(
            *self.k, "delete", "pods", "-l", "yaap.dev/id=" + pod, "--wait=true", "--timeout=90s"
        )
        self.ready.discard(pod)

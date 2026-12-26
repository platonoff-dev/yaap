from pathlib import Path

import yaml

from yaap.workspace import Kubernetes


def test_pod_profile():
    pod = Kubernetes("workers", "test:1", "kata", b"").manifest("test")
    spec = pod["spec"]
    assert spec["runtimeClassName"] == "kata"
    assert not spec["automountServiceAccountToken"]
    assert not spec["containers"][0]["securityContext"]["allowPrivilegeEscalation"]
    assert all("secret" not in v for v in spec["volumes"])
    assert (
        "runtimeClassName" not in Kubernetes("workers", "test:1", None, b"").manifest("x")["spec"]
    )


def test_manifests():
    resources = [
        doc
        for path in Path("deploy").glob("*.yaml")
        for doc in yaml.safe_load_all(path.read_text())
    ]
    by_kind = {r["kind"]: r for r in resources}
    deployment = by_kind["Deployment"]
    assert deployment["spec"]["replicas"] == 1
    assert deployment["spec"]["strategy"]["type"] == "Recreate"
    assert deployment["metadata"]["namespace"] != by_kind["Role"]["metadata"]["namespace"]
    assert {resource for rule in by_kind["Role"]["rules"] for resource in rule["resources"]} == {
        "pods",
        "pods/exec",
    }
    assert (
        by_kind["SandboxClaim"]["spec"]["warmPoolRef"]["name"]
        == by_kind["SandboxWarmPool"]["metadata"]["name"]
    )
    assert (
        by_kind["SandboxWarmPool"]["spec"]["sandboxTemplateRef"]["name"]
        == by_kind["SandboxTemplate"]["metadata"]["name"]
    )

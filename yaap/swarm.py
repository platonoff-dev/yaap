"""Competing, tested fixes in parallel worktrees with an explicit conflict decision."""

import re
import sys
from pathlib import Path

PROPOSALS = {"multiply": "price * quantity", "formula": "quantity * price"}


async def candidate(job, hub):
    name = job["name"]
    path = Path("billing.py")
    original = path.read_text()
    if "price + quantity" not in original:
        raise ValueError("expected the bundled billing fixture")
    path.write_text(original.replace("price + quantity", PROPOSALS[name]))
    await hub.tool([sys.executable, "-m", "unittest", "-v"])
    await hub.tool(["git", "commit", "-am", "Fix billing via " + name])
    commit = (await hub.tool(["git", "rev-parse", "HEAD"])).strip()
    patch = await hub.tool(["git", "show", "--format=", commit])
    await hub.emit("diff", patch=patch, revision=commit)
    await hub.call("report", text=commit)
    return {"outcome": "final", "text": commit}


async def coordinate(job, hub):
    cp = job["checkpoint"]
    msg = job["input"]
    if not cp:
        members = {}
        for name, expression in PROPOSALS.items():
            child = await hub.call(
                "spawn",
                program="candidate",
                name=name,
                placement="same_pod",
                prompt="Test the fix " + expression,
            )
            members[child["agent"]] = name
        return {"outcome": "yield", "checkpoint": {"members": members, "commits": {}}}

    commits = cp["commits"]
    if msg["kind"] == "result":
        name = cp["members"][msg["source"]]
        if name in commits or not re.fullmatch("[0-9a-f]{40}", msg["text"]):
            raise ValueError("unexpected candidate result")
        commits[name] = msg["text"]
        if len(commits) < len(PROPOSALS):
            return {"outcome": "yield", "checkpoint": cp}
        merge = await hub.tool(
            ["git", "merge-tree", "--write-tree", commits["multiply"], commits["formula"]],
            check=False,
        )
        if "CONFLICT" not in merge or "billing.py" not in merge:
            raise RuntimeError("fixture did not produce a billing conflict")
        await hub.emit("conflict", commits=commits, detail=merge)
    choice = msg["text"].strip().lower()
    if msg["kind"] != "reply" or choice not in PROPOSALS:
        return {
            "outcome": "ask_human",
            "checkpoint": cp,
            "question": "Both billing fixes pass but conflict. Reply multiply (price * quantity) or formula (quantity * price).",
        }
    await hub.tool(["git", "merge", "--ff-only", commits[choice]])
    await hub.tool([sys.executable, "-m", "unittest", "-v"])
    await hub.emit("resolved", choice=choice, revision=commits[choice])
    result = f"Selected {choice}, verified {commits[choice]}"
    await hub.emit("text", text=result)
    return {"outcome": "final", "text": result}

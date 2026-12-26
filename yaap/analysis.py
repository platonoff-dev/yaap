"""Derive transparent, evidence-linked findings from a bounded run trace."""

from collections import defaultdict


def retrospective(run, events):
    errors = []
    calls = []
    failed = []
    retries = defaultdict(list)
    actions = []
    latest_usage = {}
    for event in events:
        kind = event["kind"]
        data = event["data"]
        if kind == "error":
            errors.append(data["message"])
        elif kind == "tool_call":
            calls.append(data.get("argv") or data["packet"]["params"]["update"].get("title"))
        elif kind == "tool_result":
            cmd = tuple(data["argv"])
            if data["code"]:
                failed.append(event["seq"])
                retries[event["agent"], cmd].append(event["seq"])
            elif (event["agent"], cmd) in retries:
                actions.append(
                    {
                        "evidence": retries.pop((event["agent"], cmd)) + [event["seq"]],
                        "finding": "Command recovered after failure",
                        "suggestion": "Compare inputs and workspace changes before retrying.",
                    }
                )
        elif kind == "usage":
            latest_usage[str(event["turn"])] = data["packet"]["params"]["update"]
    for (_, cmd), seqs in retries.items():
        repeated = len(seqs) > 1
        actions.append(
            {
                "evidence": seqs,
                "command": cmd,
                "finding": "Repeated command failure" if repeated else "Failed command",
                "suggestion": "Stop identical retries and inspect the first stderr."
                if repeated
                else "Check the exit code and stderr against the subsequent review.",
            }
        )
    return {
        "run": run,
        "tools": calls,
        "errors": errors,
        "agents": sorted({e["agent"] for e in events}),
        "diffs": [e["seq"] for e in events if e["kind"] == "diff"],
        "failed_tools": failed,
        "findings": actions,
        "usage_by_turn": latest_usage,
        "through": events[-1]["seq"] if events else 0,
    }

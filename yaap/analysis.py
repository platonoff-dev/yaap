"""Collect evidence from a bounded run trace without retaining raw output pages."""

from collections import defaultdict


class Retrospective:
    def __init__(self, run):
        self.run = run
        self.errors: list[str] = []
        self.calls: list = []
        self.failed: list[int] = []
        self.retries: dict[tuple, list] = defaultdict(list)
        self.actions: list[dict] = []
        self.latest_usage: dict[str, dict] = {}
        self.agents: set[str] = set()
        self.diffs: list[int] = []
        self.through = 0
        self.titles: dict[tuple, str] = {}

    def consume(self, events):
        for event in events:
            kind = event["kind"]
            data = event["data"]
            agent = event["agent"]
            self.agents.add(agent)
            self.through = event["seq"]
            if kind == "error":
                self.errors.append(data["message"])
            elif kind == "diff":
                self.diffs.append(self.through)
            elif kind == "tool_result":
                self.result(agent, tuple(data["argv"]), data["code"] != 0)
            elif kind == "tool_call" and "argv" in data:
                self.calls.append(data["argv"])
            elif kind in ("tool_call", "tool_update"):
                update = data["packet"]["params"]["update"]
                key = (agent, event["turn"], update.get("toolCallId"))
                if kind == "tool_call":
                    self.titles[key] = update.get("title") or "untitled tool"
                    self.calls.append(self.titles[key])
                if update.get("status") in ("completed", "failed"):
                    title = self.titles.pop(key, None) or update.get("title") or str(key[2])
                    self.result(agent, (title,), update["status"] == "failed")
            elif kind == "usage":
                self.latest_usage[str(event["turn"])] = data["packet"]["params"]["update"]

    def result(self, agent, cmd, failed):
        if failed:
            self.failed.append(self.through)
            self.retries[agent, cmd].append(self.through)
        elif (agent, cmd) in self.retries:
            self.actions.append(
                {
                    "evidence": self.retries.pop((agent, cmd)) + [self.through],
                    "finding": "Command recovered after failure",
                    "suggestion": "Compare inputs and workspace changes before retrying.",
                }
            )

    def summarize(self):
        actions = self.actions.copy()
        for (_, cmd), seqs in self.retries.items():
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
            "run": self.run,
            "tools": self.calls,
            "errors": self.errors,
            "agents": sorted(self.agents),
            "diffs": self.diffs,
            "failed_tools": self.failed,
            "findings": actions,
            "usage_by_turn": self.latest_usage,
            "through": self.through,
        }

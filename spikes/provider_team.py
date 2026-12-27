"""Opt-in authenticated smoke. One live provider turn per name. Print only event counts."""

import argparse
import json
import tempfile
from collections import Counter
from pathlib import Path

from yaap.demo import running, until


def probe(name, profile):
    with tempfile.TemporaryDirectory() as tmp:
        config = Path(tmp) / "provider.json"
        config.write_text(json.dumps({name: profile}))
        with running(tmp, "--providers", str(config), "--timeout", "75") as (c, _):
            r = c.call(
                "runs",
                {
                    "provider": name,
                    "prompt": "Use only the yaap MCP team tool exactly once to count the agents on this team. "
                    "Reply only with that number. If unavailable reply NO. Do not use any other tools.",
                },
            )
            outcome = "error"
            try:
                final = until(c, r["run"], "final", timeout=90)
                outcome = "one" if final["data"]["text"].strip() == "1" else "other"
            except RuntimeError:
                pass
            trace = c.call("events", run=r["run"], limit=1000)
            kinds = Counter(e["kind"] for e in trace)
            team = sum(e["kind"] == "rpc_result" and e["data"]["method"] == "team" for e in trace)
            print(
                name,
                "team calls",
                team,
                "answer",
                outcome,
                "usage",
                kinds["usage"],
                "permission denials",
                kinds["permission"],
                "errors",
                kinds["error"],
                flush=True,
            )
            c.call("retire", {"run": r["run"]})


if __name__ == "__main__":
    profiles = json.loads(Path("deploy/providers.local.json").read_text())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("providers", nargs="+", choices=list(profiles))
    args = parser.parse_args()
    for name in args.providers:
        probe(name, profiles[name])

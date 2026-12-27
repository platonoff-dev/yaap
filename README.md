# yaap

Yet Another Agenting Platform is a self-hosted prototype for running coding agents in local Git worktrees or disposable k3s Pods. One hub coordinates teams, records ordered events in SQLite and wakes agents when a message or human reply arrives.

## Try it

Use Linux, Git, Python 3.12+ with SQLite FTS5, and [uv](https://docs.astral.sh/uv/). No cluster, cloud account or model key is needed for the local demo.

```sh
uv sync --locked --python 3.12
uv run python -m yaap.demo
```

The demo creates an isolated temporary hub. A scripted coordinator delegates a billing bug to a worker, a reviewer tests the committed change in its own worktree, and a human chats with the reviewer. The demo kills the hub while another agent waits for approval, restarts it, answers and asks an analyst to explain a deliberate tool failure. It removes the temporary state afterward.

## Keep a team running

```sh
uv run yaap serve
```

In another terminal, with jq installed

```sh
run=$(uv run yaap run --program release 'Fix the billing total and verify the release' | jq -r .run)
uv run yaap agents --run "$run"
uv run yaap trace --run "$run" --follow
```

Press Ctrl-C to detach. The release program adds a QA Pod that pulls a patch by event ID and compares the resulting Git tree with the reviewed tree. A fifth agent reads a bounded trace and reports failed commands. Once the reviewer appears, try a direct message and export the trace.

```sh
agent=$(uv run yaap agents --run "$run" | jq -r '.[] | select(.name=="reviewer") | .id')
uv run yaap chat "$agent" 'Review status?'
uv run yaap trace --agent "$agent" --kind text
uv run yaap trace --run "$run" --search quantity
uv run yaap trace --run "$run" > /tmp/yaap-run.jsonl
uv run yaap timeline "$run" "/tmp/$run.html"
uv run yaap runs --failed
```

Open the HTML snapshot locally. Select an agent or a turn bar to filter its events. Choose diff from the event menu to inspect the exact patch. The export contains the complete sanitized run, works offline and refuses to overwrite a file.

For human escalation start an approval program, then inspect its wait ID. The wait survives stopping and restarting the server with the same state.

```sh
approval=$(uv run yaap run --program approval 'Ask before release' | jq -r .run)
uv run yaap trace --run "$approval" --kind ask_human --follow
# Ctrl-C after the question appears
wait_id=$(uv run yaap agents --run "$approval" | jq -r '.[0].wait_id')
uv run yaap reply "$wait_id" 'approved'
uv run yaap trace --run "$approval"
```

To exercise parallel changes use `uv run yaap run --program swarm 'Compare fixes'` with Git 2.38+. Two workers test alternative edits on separate worktrees. The coordinator uses git merge-tree to detect the conflict without touching its index. Inspect the diff events and reply to its wait with `multiply` or `formula`. The coordinator fast-forwards only to the selected candidate and reruns the suite.

To rotate a single team member while the rest keep working, use the coordinator's agent ID as PARENT. A same-Pod helper starts at the snapshot's HEAD by default. Pass `--revision` with a full commit ID to review a sibling's committed fix.

```sh
helper=$(uv run yaap spawn "$PARENT" 'Check the change' --placement same_pod | jq -r .agent)
uv run yaap agents
# Once the helper is idle
uv run yaap remove "$helper"
```

Use `--placement new_pod` for a separate workspace. The default mock echoes its prompt. Select a configured provider with `--provider` for a live turn. Only leaves without pending work can be removed individually. Failed cleanup remains visible through cleanup_error events and is retried at startup. You can repeat the same cleanup command.

Removal and retirement **delete worktrees and worker Pods**. Save changes first. Sanitized events remain searchable.

```sh
uv run yaap retire "$run"
uv run yaap retire "$approval"
```

## How it works

```text
operator CLI ── authenticated HTTP / NDJSON ── hub ── SQLite WAL + FTS5
                                              │
                                process pipes or kubectl exec
                                              │
                                     workspace worker
                                   ╱                   ╲
                          scripted program       ACP v1 subprocess
                                                       │
                                                stdio MCP tools
```

- A run contains a team. A new Pod gets a snapshot of the configured repo's committed HEAD, or a bundled test fixture. A same-Pod child gets a separate detached Git worktree. Changes stay local unless explicitly transferred. For a real project use `--repo /absolute/path` on serve and select an ACP provider on run. The billing scripts expect the bundled fixture. The hub pins the source commit across restarts while teams are live. The workspace event records this as source, separate from the synthetic checkout revision. Retire all teams and restart to pick up a new HEAD. Keep the source commit available locally. Review tracked content before giving it to agents.
- The hub commits incoming messages and transcript entries together. A per-agent mailbox serializes turns. After a commit or restart, ready mailboxes trigger work. Human waits consume no worker process. Pods stay allocated until retirement. The hub keeps one writer and one trust domain.
- Finished steps stay finished. A lost in-flight turn is marked interrupted. Inspect its trace and workspace before using `uv run yaap resume AGENT 'next instruction'`. External side effects have no exactly-once guarantee. A missing checkout is an error.
- The CLI uses a token and URL in `.yaap/`. Set `YAAP_STATE` for a different directory, or `YAAP_URL` and `YAAP_TOKEN` for a remote authenticated client behind a secure tunnel. The server defaults to loopback. Treat the token as full operator access.

[Provider login, keys and arbitrary ACP commands](docs/PROVIDERS.md) · [k3s deployment, images and runtime classes](deploy/README.md) · [Spikes and decisions](docs/EXPERIMENTS.md)

## Transcript access

GET /runs, /agents, /events and /stream accept the operator bearer token. Use run, agent, kind, q and an exclusive after sequence for event queries. /events returns up to 200 records by default, 1,000 maximum. Trace pages target 2 MiB, with a larger single event returned alone. Keep requesting after the last seq until a page is empty. The worker protocol limits individual lines to 16 MiB. /stream returns NDJSON and accepts follow=1. The CLI's trace command collects all pages. POST /runs, /spawn, /remove, /chat, /reply, /resume and /retire mirror the CLI. The ACP session offers team, spawn, send, report, ask_human, list_runs, list_failed_runs, search_transcripts and get_run_trace as MCP tools.

Events include sequence, time, run, agent, pod, turn, kind and JSON data. Full sanitized ACP packets retain vendor extensions. A trace read records event references to avoid recursively copying history. Reasoning, system context, diffs, costs and usage are available only to the extent the provider emits them. No private chain of thought or proprietary session files are extracted. Raw tool streams can contain sensitive material. Redaction is best effort, including common credential fields, known configured key values and adjacent text fragments. It cannot catch arbitrary encodings, every chunk boundary or files written directly by tools. Text chunks can wait in memory until a line or protocol boundary. Abrupt failure can lose uncommitted buffers. Keep the database, backups and exports private.

## Optional CI callback

Set a dedicated random `YAAP_CI_TOKEN` (at least 24 characters, different from the operator token) in the hub and the trusted CI service. This enables the wait_ci MCP tool and the `ci` demo program. Start `uv run yaap run --program ci 'Check the build'` and pass the resulting wait_id from `yaap agents` to the job. The CI service can send one status to the hub over a protected channel. With WAIT_ID and YAAP_CI_TOKEN in its environment, a local test sender can run

```sh
python3 - <<'PY'
import json, os, urllib.request
payload = {"wait": os.environ["WAIT_ID"], "status": "passed"}
request = urllib.request.Request("http://127.0.0.1:8040/signal", json.dumps(payload).encode(),
    {"Authorization": "Bearer " + os.environ["YAAP_CI_TOKEN"], "Content-Type": "application/json"})
with urllib.request.urlopen(request, timeout=10) as response:
    print(response.status)
PY
```

The endpoint accepts passed, failed or cancelled. It rejects duplicate replies, extra fields and human wait IDs. The shared CI credential can answer any known CI wait on this hub. Keep it out of untrusted build steps. Automatic CI job submission and provider-specific webhook verification are outside this prototype.

## Verification and scope

```sh
uv run ruff check
uv run ruff format --check yaap tests
uv run mypy
uv run pytest -q
uv build
YAAP_CHURN=250 uv run pytest -q tests/test_e2e.py::test_churn
uv run python -m spikes.soak --seconds 90
```

Local automated tests use actual processes, Git, HTTP and deterministic providers. The k3s demo and the separate in-cluster PVC restart smoke passed on a single local node. Claude Code, Codex and Antigravity completed authenticated ACP turns and called the team MCP tool. Antigravity needed a single-use permission decision. Gemini, OpenCode, Cursor and Pi were probed without paid inference. Multi-node failover, Kata, gVisor, API gateways and subscription sign-in inside Pods remain unverified. This is a trusted single-operator prototype. Local providers run as your OS user. Do not point it at untrusted code or expose it publicly.

Earlier proposals remain available for context in [workspaces](docs/workspaces.md), [lifecycle](docs/workspace-lifecycle.md), [architecture](docs/architecture.md) and [reuse](docs/reuse.md). The existing [local setup guide](docs/local-setup.md) describes the cluster bootstrap scripts.

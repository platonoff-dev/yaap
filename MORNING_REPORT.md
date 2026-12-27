# yaap overnight report · 27 December 2026 UTC

**The v0 works locally without keys and on this single-node k3s cluster.** The most useful first run is the disposable demo. It fixes a real failing Python test in a Git fixture, sends the commit for review in a second worktree, exercises direct chat, kills the hub during an approval, resumes and asks an analyst to explain a deliberate command failure. The team decisions in the demo are scripted. Git, processes, HTTP, SQLite and the crash are real.

## Run it

From the repository root on Linux with Git, uv and Python 3.12 with SQLite FTS5

```sh
uv sync --locked --python 3.12
uv run python -m yaap.demo
```

Look for `Review passed`, `Resumed after approval` and `All workspaces retired`. The analyst should report `fixture failure`.

For a persistent local team run `uv run yaap serve` in one terminal. In another with jq installed

```sh
run=$(uv run yaap run --program release 'Fix the billing total and verify the release' | jq -r .run)
uv run yaap trace --run "$run" --follow
```

Press Ctrl-C after the coordinator reports QA passed. Then try

```sh
uv run yaap agents --run "$run"
reviewer=$(uv run yaap agents --run "$run" | jq -r '.[] | select(.name=="reviewer") | .id')
uv run yaap chat "$reviewer" 'Review status?'
uv run yaap trace --agent "$reviewer" --kind text --follow
```

After the direct reply, press Ctrl-C. Save any wanted work before retiring the team. Retirement removes its worktrees and Pods and keeps its sanitized history.

```sh
uv run yaap trace --run "$run" --search quantity
uv run yaap timeline "$run" "/tmp/$run.html"
uv run yaap retire "$run"
uv run yaap trace --run "$run" > "/tmp/$run.jsonl"
```

Open the private HTML file locally for an offline timeline, event search, diffs and tool results. The [operator guide](README.md) covers approval replies, the CI callback, team changes and the API.

## Why this stack

- **Direct ACP v1 over stdio.** I launched Rivet Sandbox Agent, T3 Code, Paseo, OpenCode serve and Coder AgentAPI. Idle server samples ranged from 34 to 709 MiB. The direct adapter preserves structured updates and avoids running an additional server per Pod. It starts a new process per turn and passes a compact checkpoint. Provider processes themselves can be expensive. The authenticated probes sampled 283–603 MiB per process tree at turn end.
- **Python 3.12, aiohttp and SQLite WAL with FTS5.** Go won the small startup and JSON benchmark. Python offered asyncio, SQLite and a standard-library worker in one toolchain. A single transaction covers mail, waits and events. Both SQLite and NATS JetStream recovered a wait in kill tests. On 50,000 synthetic events, SQLite indexed in 610 ms and searched in 0.10 ms. I also tested Postgres 17, DuckDB, JSONL and Parquet. Revisit Postgres for concurrent writers and Parquet for offline rollups.
- **Direct Pods and Git worktrees.** The hub uses local pipes or kubectl exec and sends a worker zipapp. The optional Agent Sandbox pool worked too. Three fresh claims against the supplied manifests became ready in 136–286 ms with cached images, with Pod replacement and deletion overlapping. Direct Pods simplify ownership and avoid a standing pool.

[Experiment details and sources](docs/EXPERIMENTS.md) distinguish launch measurements from inference. I evaluated Restate, Temporal and Rivet Actors from documentation. I did not benchmark ClickHouse, MinIO or an OpenTelemetry pipeline.

## What actually ran

| Area | Evidence |
|---|---|
| Provider auth | Local Claude Code with Claude Max, Codex with ChatGPT and Antigravity `agy` returned short ACP answers with usage, both directly and through yaap. Each also called the read-only team MCP tool. Antigravity required an inspected, one-time permission. |
| Other profiles | Gemini CLI, OpenCode, Cursor and Pi initialized over ACP. OpenCode opened two sessions. The others requested login in a clean home. No inference on those four. The image opened Claude, Codex, Gemini and OpenCode sessions with dummy environment keys and networking disabled. Codex needed explicit ACP authentication. |
| Team handoff | On k3s, five agents across four Pods completed the billing fixture in 8.88 s. QA fetched the patch by event sequence, applied it and verified the reviewed Git tree. The analyst cited the failed test. After a reviewer chat, the retired trace contained 164 events and 38 tool calls with matching results. |
| Failure and recovery | A separate swarm produced a real merge conflict. A human choice after SIGKILL selected one tested commit. A CI callback race accepted one of 16 replies. A k3s wait survived 4,201 silent seconds and a hub kill on the same Pod UID. Deleting the Pod instead surfaced an interruption without replay. |
| Churn and isolation | 12 live rotation cycles added and removed 24 workers without replacing the coordinator or leaving Pods. The hub could exec on workers and was denied worker Secret reads and Pod creation in its own namespace. Three sampled workers ran as UID 1000 with no effective capabilities, mounted service-account token or known key environment variables. Direct worker connections to the hub were refused. |
| Transcript size | A 19.66 MB export initially broke analyst reads because a page overflowed the worker pipe. Byte-bounded pages and incremental analysis fixed it. The final installed wheel replayed 41,618,580 bytes with 10,000 text frames and 36 large tool updates, found the target and completed analysis. Hub peak RSS was 53,172 KiB. |

The [provider guide](docs/PROVIDERS.md) covers arbitrary ACP commands, subscription logins and key profiles. The hub captures sanitized provider updates, tool inputs and results, exposed thought chunks, usage, diffs, messages, replies and timings. Agents can list failed runs, search and retrieve traces through MCP. The scripted retrospective links repeated failures and recoveries to event IDs.

## Long waits and load

I pinned separate runs to the commits available when each started. They overlap in wall time. Counts exclude the agent holding the original wait. Each driver deliberately idled between bursts, checked SQLite integrity, sequence continuity and workspace counts, then answered its original wait once and retired the last workspace.

| Revision | Duration | Result |
|---|---:|---|
| `327c744` | 7 h 46 min | One human approval survived 16 hard hub kills and 1,248 completed workflows in 156 batches. Exactly one preparation step, question, reply and final result. |
| `447bedd` | 6 h 22 min | One uninterrupted hub held a CI wait through 191 conflict resolutions and trace reconnects. Median diff search took 1.01 ms, p95 1.66 ms. Hub RSS went from 40,740 to 43,836 KiB. |
| `8eb7ca4` | 1 h | Another 960 completed workflows in 80 batches and 14 hard kills. Peak sampled hub RSS was 43,740 KiB. |
| `8eb7ca4` | 20 min | 120 conflict resolutions and reconnects around a single CI wait. |
| `f043981` wheel | 12 min | 144 more conflicts and reconnects with gap-free replay and no transport tracebacks. Median diff search took 0.90 ms, p95 1.69 ms. |

All five runs sampled 11 hub file descriptors after every batch. These are single-machine, scripted workloads. They measure recovery and cleanup without model latency.

## Final verification

A clean Git archive of `f043981` passed **33 tests in 15.61 s**, locked dependency resolution, Ruff checks and formatting, mypy, a separate 250-workspace churn test in 5.16 s, source and wheel builds, the local demo and an isolated wheel installation outside the checkout. The first wheel rehearsal exposed a noisy connection-reset traceback when a stream reader detached mid-write. A regression test reproduced it and verified complete replay on reconnection after the fix. The installed CLI also passed direct chat, search, timeline export, approval after restart and post-retirement replay. I ran the installed wheel’s full demo with real k3s Pods as well.

```sh
uv lock --check
uv run ruff check
uv run ruff format --check
uv run mypy --no-incremental
uv run pytest -q
YAAP_CHURN=250 uv run pytest -q tests/test_e2e.py::test_churn
uv build --no-sources
uv run python -m spikes.soak --seconds 90
uv run python -m spikes.steady --seconds 720 --interval 5
uv run python -m spikes.volume --frames 10000 --bytes 1048576
```

On a disposable k3s context with a default storage class, the quick path runs a local hub and real Pods

```sh
kubectl apply -f deploy/namespaces.yaml
uv run python -m yaap.demo --driver k3s --namespace yaap-workers
kubectl -n yaap-workers get pods
```

For the in-cluster hub follow [the deployment guide](deploy/README.md). Both the stock Python worker and the CLI image passed in-cluster review, Deployment restart during a pending approval, recovery from the PVC and retirement with zero remaining worker Pods. Those runs used the mock program and no provider credentials. I removed the test namespaces, temporary loopback registry and transfer tags. Local Docker images `yaap-hub:dev` (473 MB) and `yaap-worker:dev` (3.74 GB) remain available. Node image caches remain.

## Before wider deployment

1. **Choose the trust boundary.** This version assumes one trusted operator. Agents can inspect all sanitized history and invoke configured providers. Local adapters run as the operator. Add tenant isolation, transport security, per-team authorization and narrowly scoped provider egress before opening access.
2. **Provision identities independently.** No personal login was copied into a Pod. Verify each provider's current terms and add a short-lived credential or gateway flow. Live API-key billing, gateways and Pod subscription logins remain untested. Choose a project license before open-source distribution and review redistribution rights for bundled tools.
3. **Plan recovery and storage.** One writer and a local-path PVC recovered on this node. Test backup and restore, multi-node loss, quotas and retention. Workers keep an allocated Pod during waits, with no active turn process. Their emptyDir is disposable. Export important work. Inspect interrupted turns before resuming because external effects can already have occurred.
4. **Validate stronger isolation.** An unavailable RuntimeClass failed without a fallback Pod. Neither Kata nor gVisor was installed. Test the actual runtime, network policies and resource limits on each target node.
5. **Protect transcripts.** Redaction is best effort, including adjacent text fragments. Unsupported encodings and abrupt loss of buffered data remain possible. Individual protocol lines are limited to 16 MiB. Hidden instructions, unexposed reasoning, omitted tool output and native provider files are outside the capture boundary. Keep the database and exports private.

All yaap changes are committed locally on main. Gitleaks found no leaks in the session commits. Seven modified setup files and an untracked setup script were present before the session. I left them untouched and verified the committed code separately. Nothing was pushed to a remote.

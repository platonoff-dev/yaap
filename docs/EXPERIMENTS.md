# Choosing a first implementation

Decision recorded before the prototype, 2026-12-26 UTC. These are single-host observations on a Linux laptop with warm filesystem caches. Milliseconds include process and client overhead. RSS sums a process tree at a point in time and can count shared pages twice. Re-run the scripts under [spikes](../spikes/) before sizing a cluster.

## Runtime

[ACP v1](https://agentclientprotocol.com/protocol/v1/overview) over stdio won. It needs no listening service, carries structured session updates and lets an operator supply an argv array. The same client can run in a Pod or a local directory. The agent controls which events exist. Preserve the entire sanitized update alongside a searchable event kind. Keep the tool result even if a provider emits no separate stdout. Never infer private reasoning, hidden instructions, tokens or cost.

I ran `spikes/acp.py` with psutil 7.2.2. Empty HOME by default. With `--login --prompt`, a temporary cwd and the existing CLI home, I requested a single “OK” without tools, then opened a second session on the same process. The script only prints metadata. Times below are cumulative from launch. All three authenticated runs returned end_turn, text and usage. No new credentials, model API keys or proxy were needed.

| Executable | Init ms | Session ms | End ms / tree MiB | Second session ms / MiB |
|---|---:|---:|---:|---:|
| agy acp 1.6.4 | 112 | 1589 | 5017 / 283 | 5125 / 289 |
| @agentclientprotocol/codex-acp 2.18.0 | 314 | 1213 | 3801 / 603 | 3836 / 612 |
| @agentclientprotocol/claude-agent-acp 0.120.1 | 295 | 465 | 1767 / 331 | 1910 / 497 |
| gemini --acp 0.74.1 (empty home) | 1200 | 1257, -32000 | no login / 441 | — |
| opencode acp 1.19.6 (empty home) | 729 | 1131 | no prompt | 1138 / 596 |

Empty-home Codex and agy also returned -32000. Claude opened two sessions even without a login. Session creation alone says little about inference access. Host login status showed ChatGPT and Claude Max. Adapters can bundle their own CLI. [Codex](https://github.com/agentclientprotocol/codex-acp/blob/main/README.md) offers ChatGPT or keys. [Claude](https://github.com/agentclientprotocol/claude-agent-acp) uses the SDK. Check [Anthropic's usage restrictions](https://code.claude.com/docs/en/legal-and-compliance) before any deployment, especially for shared services. A successful personal smoke grants no redistribution or pooling rights. [Gemini](https://geminicli.com/docs/get-started/authentication/) advertised Google, key, Vertex and gateway. [Antigravity](https://antigravity.google/docs/ide/extensions/acp/) has a distinct login and native ACP. [OpenCode](https://opencode.ai/docs/cli/acp/) delegates provider setup. Cursor and Pi were initially desk research. Follow-up probes used the [Cursor ACP registry](https://github.com/agentclientprotocol/registry/blob/main/cursor/agent.json) build 2026.12.23 and [Pi bridge](https://github.com/openma-ai/pi-acp) 0.1.9 with Pi 1.12.0. Cursor initialized in 704 ms / 211 MiB, Pi in 529 ms / 172 MiB. Both returned -32000 on session/new with empty HOME. Pi initially exited before initialize. An explicit --pi-package-dir resolved its peer discovery error.

I also launched each candidate in `spikes/servers.py` on loopback, waited for TCP connect and sampled RSS one second later. These numbers measure the server shell, **excluding an actual model turn**. Capability notes draw on documentation and CLI help. I did not run the provider matrix through these servers.

| Candidate | ms / MiB | Fit |
|---|---:|---|
| [Rivet Sandbox Agent](https://sandboxagent.dev/docs/api-reference/operations/post_v1_acp/) 0.5.9 | 42 / 60 | Strong alternative for remote multiplexing with ACP over HTTP. Another server to authenticate, version and reconcile per Pod. |
| [T3 Code](https://github.com/pingdotgg/t3code/blob/main/docs/user/providers-acp.md) 0.1.18 | 789 / 709 | Built-ins, arbitrary ACP, sign-in and rich sessions. First CLI download exceeded the 15 s probe. Retried after caching. Better as a user-facing server than a disposable sidecar. |
| [Paseo](https://github.com/getpaseo/paseo/blob/main/docs/architecture.md) 0.22.4 | 1274 / 663 | Native provider clients, provider-managed auth and a multi-session daemon. Relay disabled. Arbitrary binary parity unproven. |
| [OpenCode serve](https://opencode.ai/docs/server/) 1.19.6 | 547 / 278 | Useful session and event API for its own engine. Cannot assume all other CLIs' subscription paths and event shapes. |
| [Coder AgentAPI](https://github.com/coder/agentapi) 0.12.2 | 22 / 34 | Custom cat PTY. Broad interactive CLI support but screen text loses tool structure. Help now also offers experimental ACP, untested. |

Server churn and simultaneous model concurrency are unmeasured in this spike. Avoid an idle daemon per agent. Start a process per turn and keep explicit handoff context in the hub. This trades startup cost and native session continuity for bounded lifetime and straightforward recovery.

## Storage and durability

`uv run --with duckdb spikes/lake.py` generated 50,000 synthetic events with repetitive 512-byte outputs and 51 “flaky” hits. I also passed a temporary, network-disabled Postgres 17 Docker container name. Local storage, single bulk load, warm indexes, no concurrent writers.

| Experiment | Observed |
|---|---|
| SQLite WAL + external-content FTS5 | 610 ms indexed insert, 0.10 ms search vs 9.56 ms LIKE, 0.20 ms for a 100-event trace, 31.55 MB |
| Postgres 17 JSONB | COPY 116 ms, index builds 23 + 475 ms, GIN count 0.57 ms, run count 0.27 ms. Counts return fewer bytes than full rows |
| DuckDB 2.0.1 | JSONL write 22 ms / 29.68 MB, infer + count 107 ms, Parquet conversion 79 ms / 0.21 MB, count 1.28 ms. Artificial repetition hugely favors compression |

Use SQLite with a sequence key, run, agent, turn, timestamp, kind and JSON payload. Index sanitized text for agent queries and export ordered JSONL for offline DuckDB. Keep Postgres for multiple writers. Object storage, ClickHouse and MinIO were not exercised. [OpenTelemetry GenAI](https://opentelemetry.io/blog/2026/genai-observability/) is a useful downstream projection. Content capture varies and an HTTP gateway misses CLI traffic. Capture at source, scrub before persistence, and avoid copying native auth stores or raw transcript files by default.

`spikes/restart.py` killed a waiting Python process with SIGKILL and answered from a new connection. SQLite conditional update rejected a second answer (0.25 ms recovery). [JetStream](https://docs.nats.io/using-nats/developer/develop_jetstream) 2.12.4 with nats-py 2.17.0 reattached a durable pull consumer and acknowledged the reply (3.41 ms). The broker stayed up. Different work, no throughput claim. SQLite can atomically update inbox, wait, result and transcript. Dispatch on commit and startup. Mark interrupted external actions uncertain to avoid blind replay. [Restate signals](https://docs.restate.dev/develop/python/external-events), [Temporal](https://docs.temporal.io/ai) and [Rivet Actors](https://rivet.dev/actors/docs/) are credible suspension or replay options evaluated on paper. Revisit when a second hub or distributed timers justify another service.

## Workspaces and language

`spikes/cluster.sh` ran against local k3s v1.37.4+k3s1 with Agent Sandbox v1beta1 CRDs. In a throwaway namespace, cached Alpine direct Pod ready took 432 ms, pool ready 457 ms and warm claim 276 ms. The pool started a replacement immediately. Deleted the claim, pool and namespace. For v0 choose direct Pods with a scoped exec channel and separate git worktrees. A warm pool can reduce latency but holds idle capacity and adds ownership transitions. Use disposable volumes, disable service account mounts and keep cluster credentials in the hub. Neither Kata nor gVisor was installed here. Request a named RuntimeClass and fail if unavailable. Avoid a raw shared subscription Secret in a multi-agent Pod. Prefer a dedicated identity or scoped gateway.

`spikes/languages.sh` timed startup and reading 10k JSON lines. Compiled Go 1.27 took 20 ms / 8,224 KiB, Node 24 took 50 ms / 67,044 KiB and Python 3.12 took 30 ms / 11,556 KiB. Node buffered all rows. This is a rough cost check. Choose Python 3.12 for the hub, CLI and runtime for built-in SQLite, asyncio subprocesses, easy offline analysis and a small standard-library worker. Go remains attractive for a static worker. Keep workspace provisioning and runtime protocols replaceable.

## Follow-up on ingest and query size

The real adapter and hub revealed a failure the synthetic lake benchmark missed. With 2,000 text frames and 36 tool updates of 512 KiB each, a 19.66 MB NDJSON export succeeded while the scripted analyst failed. A page of 200 rows exceeded the worker's 16 MiB line reader. Trace queries now use a roughly 2 MiB byte budget in addition to the count limit. A single larger event advances the cursor alone. The analyst retains evidence and summaries across pages. Its output and individual event frames must still fit the transport.

```sh
uv run python -m spikes.volume --frames 2000 --bytes 524288
uv run python -m spikes.volume --frames 10000 --bytes 1048576
```

Both passed end to end after the fix. The larger case exported 41,618,418 bytes. Worker start through final took 4.471 s, a search returning a whole 1 MiB match took 6.25 ms, and the hub reported a 53,812 KiB high-water RSS. These are local synthetic outputs with very repetitive text and no model latency. They do not predict multi-tenant throughput.

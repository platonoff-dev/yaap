# Provider profiles

Use one trusted operator per hub. Each agent in that hub can read all sanitized transcripts through the analysis tools and launch any configured provider. Pick only the entries that operator may use. The hub reads an explicit JSON map when starting. It never accepts command lines from chat.

## Local CLI auth

[Local profiles](../deploy/providers.local.json) expose the operator's HOME to the selected runtime. This is a convenience for a trusted local repository. The local driver runs under your UID and **does not isolate the filesystem**. Prefer a separate OS account for experimentation. Personal login eligibility depends on the provider and plan. Do not export, share, or pool OAuth tokens. No login material belongs in this repository.

```sh
npm install -g @agentclientprotocol/claude-agent-acp@0.120.1 @agentclientprotocol/codex-acp@2.18.0
# Install and sign in with your official CLI first. Check its login status.
uv run yaap serve --providers deploy/providers.local.json
# Separate shell, one billable or quota-consuming turn
uv run yaap run --provider codex 'Reply OK without using tools'
uv run yaap trace --follow
```

| Profile | Command | Login and evidence |
|---|---|---|
| claude | claude-agent-acp | Official Claude Code login. Personal Claude Max smoke returned OK via the [ACP adapter](https://github.com/agentclientprotocol/claude-agent-acp). Follow [Anthropic's guidance](https://code.claude.com/docs/en/legal-and-compliance) for SDK and third-party use. Prefer an API account for services. |
| codex | codex-acp | `codex login` with ChatGPT. Passed via [Codex ACP](https://github.com/agentclientprotocol/codex-acp). |
| agy | agy acp | Existing login passed. Google documents [ACP-specific login](https://antigravity.google/docs/ide/extensions/acp/) with `agy acp --login` or Gemini API auth. |
| gemini | gemini --acp | [Sign in interactively](https://geminicli.com/docs/get-started/authentication/) in the same home first. Handshake tested. Clean HOME required auth. |
| opencode | opencode acp | [Configure its provider](https://opencode.ai/docs/cli/acp/) first. Handshake and two sessions tested, no paid turn. |
| cursor | cursor-agent acp | [Registry build](https://github.com/agentclientprotocol/registry/blob/main/cursor/agent.json) 2026.12.23 initialized, then requested cursor_login. No inference tested. |
| pi | openma-pi-acp | [Community bridge](https://github.com/openma-ai/pi-acp) 0.1.9 with Pi 1.12.0 initialized, then required auth. Run Pi and use /login on a supported provider. For a private npm prefix add `--pi-package-dir` and the absolute directory of `@earendil-works/pi-coding-agent` to argv. No inference tested. |

The two authenticated smoke passes used three tiny prompts each, one per authenticated runtime. First the spike, then the actual hub. Those calls exercised text and usage. The automated ACP peer exercises permission denial, MCP calls, public thought chunks, tool inputs, raw results and diffs. No claim of feature parity across vendors.

## Keys and arbitrary commands

Copy [the key examples](../deploy/providers.keys.json) to a private config and keep only entries whose environment variables are available. Supply values through your process manager. Use `--providers path/to/config.json`. These entries pass only named variables to a clean, workspace-local HOME. New CLI versions can require a one-time auth selection. Key mode has not been verified against a paid backend. For a gateway add only the provider-supported base URL variable and a short-lived scoped key. There is no transparent interception of CLI traffic. Arbitrary ACP v1 servers use the same profile format.

```json
{"custom":{"argv":["/opt/bin/agent","--acp"],"auth":"local","model":"configured-by-agent"}}
```

The model and auth fields describe configured intent for telemetry. Configure model selection inside the CLI. Absolute executable paths work best. The hub never invokes a shell. A provider must speak newline-delimited ACP v1 over stdin/stdout, support session/new and session/prompt, and handle its own auth. It gets a stdio MCP server in session/new. Support for that server varies. Client filesystem and terminal capabilities are absent. Permission requests are cancelled by default. Tools the CLI executes autonomously remain subject to its own settings and the workspace boundary.

Each turn starts fresh. The next prompt includes a compact checkpoint of the preceding request, response and outstanding question. Use get_run_trace for deeper context. A provider should call report when a delegated task is complete and end its turn after asking a human. The hub commits the wait and checkpoint before acknowledging the MCP request. It allows up to two seconds to drain trailing usage and text, then releases the mailbox even if the provider hangs. A crash before the checkpoint leaves an interrupted turn requiring operator review. See [deployment notes](../deploy/README.md) for the separate Pod identity model.

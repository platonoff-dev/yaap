# How yaap could run its first pair of agents

**Earlier exploration.** The [workspace proposal](workspaces.md) replaces the per-machine worker and scheduling design below. The agent runtime and handoff model remain open.

Start with one coordinator and one worker per machine. The coordinator runs the agent conversations and calls model providers. Workers run tools in disposable sandboxes. Both processes can run on the same host. Adding a second machine should only require enrolling another worker and giving it a sandbox profile.

The key decision is **what moves between machines**. Give each agent a durable identity and conversation in the coordinator. Hand off a specific version of the code and a message. A tester can reproduce exactly what it received while the implementer keeps its own context.

## Components

```mermaid
flowchart TB
    CLI[Operator CLI] -->|submit, follow, cancel| C
    subgraph Server
        C[Coordinator API and run controller]
        C --> S[Scheduler]
        C --> A[Agent loop and provider adapters]
        C --> D[(SQLite)]
        C --> F[(Artifact directory)]
    end
    A -->|model requests| P[Model providers]
    W1[Workstation worker] -->|poll, renew, report| C
    W2[Build host worker] -->|poll, renew, report| C
    W1 --> B1[Implementer sandbox]
    W2 --> B2[Tester sandbox]
```

The arrows show who initiates contact. Workers fetch commands and artifacts over the same outbound connection they use to report results. The coordinator needs no inbound access to worker hosts.

| Part | Owns |
| --- | --- |
| CLI | Submit a repository snapshot and goal, follow events, inspect messages and tool output, download the final patch, cancel a run. |
| Run controller | Create agent sessions, route messages, enforce turn and time limits, and decide when the run ends. |
| Scheduler | Match queued work to a worker, reserve capacity, and expire assignments when workers disappear. |
| Agent loop | Build the next model request from session history, validate requested tools, dispatch calls, and record results. |
| Worker | Advertise available profiles and slots, prepare workspaces, execute commands, collect outputs, and destroy sandboxes. |
| Storage | Keep run state and ordered events in SQLite. Store immutable source snapshots, patches, and large logs as files addressed by digest. |

These are modules in two long-running programs. SQLite and the artifact directory live on the coordinator host. The first deployment assumes one operator, trusted worker hosts, and a single active coordinator.

## Units of work

- A **run** is one user goal, a base source snapshot, a budget, and a set of agent sessions.
- A **session** belongs to one agent in the run. It has a role, provider and model, allowed tools, a sandbox profile, conversation history, and a current source version.
- A **task** asks one session to do something with a specific input version. It can span multiple model calls and tool executions. A session handles one task at a time.
- An **attempt** is one execution of a task on a worker. It owns a temporary sandbox and a renewable lease. The scheduler places attempts, so a conversation can outlive its worker.
- A **message** records sender, recipient, body, and optional artifact references. A **handoff** creates a message and queues a task for the recipient in one database transaction. Ordinary messages never start work on their own.

## Worker protocol

Use authenticated HTTPS with a separate revocable token per worker. The operator registers each worker with its allowed profiles. Scope artifact access to the active assignment.

| Worker request | Coordinator response |
| --- | --- |
| Claim with worker ID, profiles, and free slots | Attempt ID, lease deadline, profile, and input snapshot, or no work |
| Report ready after sandbox setup | Confirmation that the agent loop can begin |
| Poll with attempt ID and last acknowledged command | Next command with a stable ID, wait, or cancel |
| Renew with attempt ID | Updated deadline or stop instruction |
| Report command result or uploaded snapshot | Acknowledgment or rejection if the attempt is stale |
| Confirm cleanup | Release the slot |

Renew independently of command polling so a long test can keep its lease. A worker that receives a repeated command ID returns the recorded result or reports its current status.

## Walkthrough — fix a failing test

1. The operator submits a goal and a clean Git revision. The CLI uploads the tracked source at that revision, excluding Git history. The coordinator creates an implementer session and a tester session, each with its own model and profile.
2. The workstation claims the implementer task. Its worker unpacks the source into a fresh sandbox. The coordinator calls the implementer's model and sends file and shell operations to that sandbox. The worker returns results tagged with the attempt and tool call IDs.
3. The implementer requests a test. The worker captures the edited source, including new source files, under the project's export rules. The coordinator stores snapshot **S1**, queues the tester with S1 and the test request, and marks the implementer as waiting. The workstation releases its slot.
4. A build host claims the tester task and starts from S1. The tester runs the configured suite. The coordinator records the command, exit status, and log against S1. On failure, the tester sends a diagnosis to the implementer. The controller wakes the implementer with S1 and those results.
5. The implementer resumes in a fresh sandbox, fixes the failure, and hands off **S2**. A successful test of S2 lets the controller finish the run and offer a patch from the base revision to S2. A late result for S1 cannot approve S2.

For this workflow, only the implementer publishes source versions. The tester runs a fixed command in a fresh copy and can inspect the output. Its verdict comes from the command exit status. A model can explain a failure but cannot declare an untested version green. The operator decides whether to apply the patch.

## Boundaries and recovery

**Placement.** A worker advertises locally configured profiles, labels, and free slots. A profile specifies a pinned image, CPU and memory limits, timeout, filesystem access, and network policy. On a poll, the scheduler atomically leases the oldest compatible queued task. Show unmet requirements when nothing matches. Use a single slot per worker initially.

**Isolation.** Start with Linux containers on trusted hosts. The worker maps an allowed profile name to local settings and rejects unsupported limits. Give each attempt a writable workspace, no host home or runtime socket, and network disabled by default. Bake test dependencies into the image. Keep model credentials on the coordinator. The operator chooses which providers may receive source and tool output. This design assumes the operator trusts the repository enough to run it on those hosts.

**Provider support.** Each adapter accepts a model, messages, and tool definitions and returns text, structured tool requests, usage when available, and a stop reason. Preserve provider-specific continuation data within the session. Check required capabilities before scheduling. Agents communicate through yaap messages so the tester never needs to interpret another provider's private session format.

**Disconnection.** The worker renews a lease while its sandbox is active. If renewal fails, it stops execution at the lease deadline and removes the sandbox. The coordinator rejects results from expired or superseded attempts. Requeue a fixed test against the same snapshot. Mark interrupted editing work for operator review and offer to resume from the last published snapshot. Unpublished edits can be lost.

**Restart and cancellation.** Persist task transitions, lease IDs, messages, model replies, tool requests and results, and artifact references. Write artifact bytes before committing references. Deduplicate repeated reports by attempt and call ID. After restart, reconcile live attempts with workers and flag commands with unknown outcomes for review. Never blindly replay a shell command. Cancellation stops new assignments and model calls, signals active workers, and discards late results. Show cleanup as pending until the worker confirms it. Workers remove abandoned sandboxes on startup.

## First working version

First run the entire example on one machine with two profiles and one worker slot. This exercises releasing the implementer's slot while it waits. Then move the tester profile to a second machine and use a second provider without changing the workflow.

The milestone is complete when an operator can watch a failing test lead to a fix, download the exact tested patch, and inspect the messages and logs after a coordinator restart. Also test cancellation, a disconnected worker, duplicate reports, and a stale passing result.

Defer arbitrary workflow graphs, concurrent edits to the same source tree, automatic pushes, multi-user access, and high availability.

## Decisions to revisit before implementation

1. **Agent runtime.** This proposal assumes yaap owns the model and tool loop. If running existing coding CLIs is the priority, put a runtime adapter on the worker instead. That changes where credentials, session state, and tool permissions live.
2. **Source transport.** Full snapshots simplify the first handoff. Large repositories, submodules, or private dependencies may justify a Git-backed workspace service.
3. **Trust model.** Running untrusted pull requests or sharing workers among unrelated users would require a separate isolation design before supporting those workloads.

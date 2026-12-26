# Layer 1 — workspaces

**Proposal for discussion.** Use one Kubernetes cluster for machines that can participate in the same cluster. Start with ordinary Linux Pods and add KubeVirt on virtualization-capable nodes for workloads that need a guest kernel. Validate both paths before building an agent scheduler.

## Why Kubernetes?

[Kubernetes scheduling](https://kubernetes.io/docs/concepts/scheduling-eviction/kube-scheduler/) already handles placement from resource requests and constraints. Let the cluster choose the machine. yaap decides which workspace to request, who can access it, and when to release it. This replaces the earlier proposal for a yaap worker and slot scheduler on every host.

[Incus](https://linuxcontainers.org/incus/docs/main/explanation/instances/) is the alternative I'd try for a small installation focused on full Linux environments. It manages system containers and VMs together and avoids operating Kubernetes plus KubeVirt. Prefer Kubernetes if we want to reuse existing cluster storage, networking, quotas, and placement. If most machines are intermittently connected personal devices, test connectivity and storage assumptions before committing to a single cluster.

## What a user configures

A workspace is a named environment with its own files, permissions, and lifetime. It can exist before an agent starts and remain available after it stops. A reusable profile supplies defaults and limits. A project binds repositories, context, and connectors. Launching a workspace should take a profile and a task, with optional overrides.

Illustrative resolved request, independent of Kubernetes manifests:

```yaml
profile: linux-dev
compute: { kind: pod, image: dev-tools, cpu: 4, memory: 8Gi }
storage: { size: 30Gi }
lifecycle: { onRunEnd: stop, retainAfterStop: 24h }
repositories:
  - { source: team/service, revision: main, path: service, access: edit }
  - { source: team/sdk, revision: v2, path: sdk, access: read }
context:
  - { source: project/conventions, as: file }
  - { source: issues/123, as: initial-message }
connectors:
  - { name: issues, actions: [read], scope: team/service }
capabilities: [shell, run-tests]
network: restricted
```

Resolve refs to commits and images to digests at launch. Show the effective configuration before starting, including grants, context sources, and retention. Reject overrides outside the operator's policy. Editing a checkout grants no remote push rights. A copied issue is a snapshot. Ongoing access to the issue tracker requires a connector grant.

## Moving parts

| Part | Responsibility |
| --- | --- |
| Workspace controller in yaap | Persist desired state, validate requests, create and reconcile cluster resources by workspace ID, report readiness and clean up. Start with a database record and Kubernetes API client. |
| Kubernetes | Schedule Pods, provision persistent volumes through the configured storage class, apply resource limits and enforce network rules through a compatible network plugin. |
| KubeVirt | Manage VM lifecycle and guest disks on eligible nodes. Support a guest OS image or an explicit [kernel and initrd](https://kubevirt.io/user-guide/virtual_machines/boot_from_external_source/). |
| Workspace process | Start inside the Pod or guest, prepare files once per workspace, launch or attach to the runtime, and maintain an outbound authenticated control connection. |
| Connector service in yaap | Check each requested action against the workspace grant, use credentials held outside the workspace, and record the result. |

Start with a namespace per workspace, no automatic Kubernetes API token in the workload, and restricted egress to approved services. Verify network enforcement separately for Pods and guests. A profile that needs guest root gets a VM. Never silently substitute a privileged Pod. Treat the workspace process as subject to guest failure or tampering. Keep authorization and forced shutdown outside the guest.

Evaluate [Kubernetes Agent Sandbox](https://agent-sandbox.sigs.k8s.io/docs/) for Pod lifecycle and reusable templates before writing equivalent machinery. Keep the user-facing profile independent of that choice.

## Lifecycle and steering

See the [workspace lifecycle](workspace-lifecycle.md) for persistent and ephemeral presets, shutdown, and recovery.

1. **Create.** Record the resolved request. Provision storage and a Pod or VM. Report whether the workspace is waiting for placement, booting, or preparing sources. Mark it ready only after the workspace process connects and confirms setup.
2. **Attach.** A CLI or editor uses the workspace ID to watch ordered events and send instructions. Start with follow, send a message, interrupt the current turn, and stop the workspace. Runtime adapters advertise what they support. Distinguish queued, delivered, and acknowledged instructions. If live injection is unavailable, offer delivery at the next turn. A terminal is useful for inspection but cannot guarantee an agent received an instruction.
3. **Reconnect.** Keep the conversation and pending instructions outside the workspace. Resume the event stream from the last seen sequence number. After a disconnect, show uncertain delivery explicitly. Avoid automatically repeating an instruction with side effects.
4. **Stop or delete.** Stop revokes connector access and shuts down compute through the cluster API even if the runtime is unresponsive. Show pending shutdown until confirmed. Retain the work volume for the configured period. Restart reattaches it without overwriting edits. Delete removes managed resources and reports any cleanup failures.

Expose lifecycle events, last contact, and startup errors first. Defer dashboards and metrics infrastructure. Use the same attach interface for future integrations with existing tools.

## Which kernel needs to survive?

For a full OS development environment, run the agent inside the VM. A guest reboot interrupts the control connection. For kernel experiments, keep the agent in a Pod and give it a disposable target VM. Allow it to boot an approved build, read the serial console, and reset that target through scoped yaap actions. A broken kernel then leaves the agent and its working tree accessible.

## First experiment

Use a scripted process in place of a model. Start a Pod, edit a checkout, interrupt a running command, disconnect and reattach, then stop and restart with edits intact. Verify a forbidden connector action fails. Repeat with a KubeVirt guest and confirm the requested kernel with `uname -r`. Finally, reboot a separate target VM while steering the Pod process. Record startup time, storage constraints, and failure behavior before choosing the default profiles.

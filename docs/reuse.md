# Can we assemble yaap from existing projects?

**Recommendation for evaluation.** Try Coder Community as a complete installation first. If it passes the workflow below, yaap can start as a set of templates, project instructions, and integration examples. No new service is necessary in that case. This is documentation research, not a deployment test.

## What problem are we solving?

Three descriptions predict different requirements.

- A batch scheduler should need resource placement and retries. It does, but the [walkthrough](architecture.md) also needs a conversation that survives worker loss. A job queue alone cannot own it.
- A sandbox service should need isolation and expiry. It does, but the [lifecycle proposal](workspace-lifecycle.md) also needs an editable checkout after a stop and an opportunity to keep failed work.
- A self-hosted development environment with agent orchestration should need independent workspace and conversation lifetimes. That predicts both attaching a human editor mid-task and resuming a chat after compute is replaced. Both appear in the [workspace design](workspaces.md).

The drafts assume yaap owns each lifecycle. That leads from per-host leases to a Kubernetes controller, an in-guest process, and custom recovery logic. Main has only the initial README (20651ad). No deployed compatibility constraint or failed implementation justifies those choices. Self-hosting, steering, multiple machines and providers, configurable access, both retention modes, and a guest kernel are requirements. A particular scheduler, namespace layout, volume type, and agent runtime are proposals.

## Three approaches

### 1. Use a development platform end to end

[Coder Agents](https://coder.com/docs/coder-agents) runs the model loop in the control plane. It stores chat outside the workspace, accepts mid-task instructions, supports multiple providers and model selection for child agents, and lets a person open the workspace in an editor. [Projects](https://coder.com/docs/coder-agents/projects) share instructions, skills, and memory. [Templates](https://coder.com/docs/templates/extending-templates/resource-persistence) decide which resources survive stop. Use the [Kubernetes template](https://registry.coder.com/templates/kubernetes) as a baseline.

A [community KubeVirt template](https://github.com/sulo1337/coder-kubevirt-template) documents full root disk persistence. Review its namespace-wide Secret permissions before deployment. It demonstrates a VM as the workspace. A separate Pod controlling a replaceable VM with a [custom kernel](https://kubevirt.io/user-guide/virtual_machines/boot_from_external_source/) still needs a template and a scoped way to reboot and read the target console.

[Community and Premium allow five concurrently active Coder Agents per deployment](https://coder.com/docs/coder-agents/licensing-usage). Root chats own agent messaging and workspace creation. A child cannot independently create a tester workspace or message peers through those tools. Test two independent chats before assuming the original cross-machine example works. [Tools use the chat owner's permissions](https://coder.com/docs/coder-agents/tools), so verify that a restricted tester cannot inherit broader write access.

### 2. Adopt a Kubernetes agent platform

[OpenShift Online Agent Control Plane](https://github.com/openshift-online/agent-control-plane) combines Git-managed agent definitions, schedules, OpenShell sandboxes, credential mediation, MCP tools and streamed sessions. Its README describes mid-run steering in development environments. Verify that behavior in the intended deployment. Borrow the separation of project credentials from per-agent bindings. Prefer this route if scheduled automation becomes the main use case. Persistent personal workspaces and KubeVirt still need proof.

### 3. Assemble only the missing parts

[Kubernetes Agent Sandbox](https://agent-sandbox.sigs.k8s.io/docs/sandbox/lifecycle/) already handles Pod expiry and retention. A direct Sandbox with Retain keeps template-created claims. Expiring a SandboxClaim deletes its Sandbox even if the claim itself is retained. Test that distinction before promising a recovery window. A shutdown timestamp alone cannot know whether a patch upload succeeded.

[Sandbox Agent](https://sandboxagent.dev/docs/sdk-overview/) can supply the in-workspace process for multiple coding runtimes, with session events and permission handling. Verify steering per adapter and version, as illustrated by [Codex ACP](https://github.com/agentclientprotocol/codex-acp/blob/main/docs/steering.md). Use this only if existing runtime control falls short. Leave VM lifecycle to KubeVirt.

## Smallest useful trial

1. **Drop the custom worker, controller, and runtime from the first trial.** Publish a Coder Pod template with a retained work directory. Steer a running agent, reconnect from an editor, stop and start, and verify dirty files and chat separately.
2. **Add a disposable tester template.** Send an immutable change from one chat to another on a different node and provider. Require the result to identify the tested revision. Deny remote writes. Break output publication and verify the only copy survives. Record every manual step. Add a handoff or cleanup integration only where the platform falls short.
3. **Add a systems profile.** First restart a VM workspace with a dirty root disk. Then boot a disposable target with a chosen kernel, lose the guest, and read its console while the controlling agent remains reachable. Keep these as separate tests.
4. **Decide ownership from the failures.** Keep Coder provisioning if only coordination fails. Evaluate the Kubernetes components directly if template lifecycle prevents safe retention or target control. Avoid two controllers independently deleting the same storage.

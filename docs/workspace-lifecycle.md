# Workspace lifecycle

**Proposal.** Give every workspace a stable ID and a work volume. Let users choose how long to keep the files independently of how long to run compute. A workspace can outlive many agents, and an agent session can continue after a workspace is gone.

## What users choose

| Preset | When the owning run ends | After compute stops |
| --- | --- | --- |
| Persistent development | Leave available for another task | Keep until explicitly deleted |
| Ephemeral task | Publish requested outputs, then stop | Delete immediately |
| Temporary review | Publish requested outputs, then stop | Keep for 24 hours for inspection or restart |

The third preset is an ephemeral workspace with a grace period. These are examples of two settings, not three implementations.

```yaml
lifecycle:
  onRunEnd: stop          # stop or keepRunning
  retainAfterStop: 24h    # 0s, a duration, or forever
```

A run owns an ephemeral workspace. A run borrowing a personal workspace cannot change its lifetime. Completion, failure, or cancellation of the owning run triggers the configured action once. Restarting a retained workspace for inspection does not repeat that action. A finished turn, a handoff, waiting for approval, and closing the client all leave the workspace running. Defer idle shutdown until we can distinguish waiting from abandoned work.

**Stop can discard files when retention is zero.** Label that action “Stop and delete” and show what will be lost. Offer “Keep workspace” before teardown to change retention to forever without copying data. For example, keep a failing test environment while it is still running, inspect it, then decide whether to stop compute or delete everything. Keeping files does not extend permissions.

## State and ownership

Persist desired state (`running`, `stopped`, or `deleted`) separately from observed phase. A controller reconciles the two after every change and on restart. Only the controller creates or removes infrastructure. Clients submit intent against the current workspace revision.

| Observed phase | What it means | What happens next |
| --- | --- | --- |
| Pending | Request accepted, waiting for capacity or storage | Report placement and provisioning reasons |
| Starting | Compute allocated, workspace process preparing files | Become ready after authentication and setup |
| Ready | Workspace accepts commands, even if no agent is running | Attach, start work, interrupt a turn, or stop |
| Stopping | New work blocked, shutdown in progress | Confirm compute is gone before releasing storage |
| Stopped | Compute gone, files retained | Start again or delete at expiry |
| Deleting | Cleanup committed, restart disabled | Retry until managed resources are accounted for |
| Deleted | Workspace ID retired | Keep a minimal deletion record |

Stop and delete are valid during provisioning. Delete also works on a running workspace and goes through shutdown. Record failures and lost contact as conditions with a reason, last contact, and recovery action. A disconnected workspace cannot accept commands even if its last known phase was Ready.

## What survives

- **Work volume.** Mount repositories and declared durable directories under `/work`. Initialize each checkout once, recording completion on the volume. On restart, verify the mount and reuse existing files, including uncommitted edits. If expected storage is missing, block startup instead of silently cloning a clean tree.
- **Compute.** A stop loses processes, RAM, terminals, and scratch files. Recreate Pods with the pinned image. For VMs, explicitly declare whether the guest root disk persists. Keep a persistent root disk for OS development and a disposable root for repeatable boot tests. A target VM can reboot independently of its parent workspace.
- **Control plane.** Store the resolved profile, agent messages, command acknowledgments, and published artifacts outside the workspace. Give transcripts and artifacts their own retention policy. Workspace deletion alone does not erase exported data.
- **Access.** Issue fresh credentials on each start after checking current permissions. A restart never silently refreshes repository revisions or injects the initial prompt a second time. Resuming a model session depends on the runtime. Otherwise offer a new session with the saved context.

## Shutdown and recovery rules

1. **Finish.** For automatic shutdown, stop assigning work and export declared outputs before teardown. Confirm the artifact IDs and source revision. If export fails, stop compute and place the volume on a visible recovery hold instead of deleting the only copy. Offer retry using a temporary read-only mount, keep, or explicit discard. Suspend expiry while held and recompute the deadline when the hold clears. Skip this hold for an explicit destructive delete.
2. **Stop.** Revoke connector access and reject new actions immediately. Ask the workspace process to terminate active work, then enforce shutdown through the cluster after a bounded grace period. Stop associated target VMs too. Cancellation interrupts the agent before exporting available outputs. An emergency stop never waits for an upload. Preserve an unexported volume for recovery if required outputs are missing.
3. **Expire.** Calculate the deadline once from confirmed stop time. Persist it across controller restarts. Start or keep cancels expiry atomically if cleanup has not begun. A stale cleanup request must check the workspace revision and deadline again before claiming deletion. Once deletion wins, reject restart.
4. **Recover.** Give each start a new generation. Ignore stale control messages from previous generations. If a node disappears, block replacement until the old writer is confirmed stopped or isolated from storage. Restore the environment first and mark interrupted agent work for review. Never rerun a shell command solely because its acknowledgment was lost.

## Kubernetes mapping

Use a workspace-owned persistent volume claim even for short-lived workspaces initially. This makes “Keep workspace” and export recovery possible after compute disappears. The cost is provisioning latency and storage consumption. Measure both before adding a scratch-only option.

For Pods, stop by removing the Pod while keeping the claim. For KubeVirt, use [manual run strategy](https://kubevirt.io/user-guide/compute/run_strategies/) and explicit start and stop operations. Check actual guest termination. Keep the namespace until deletion. Inspect the [storage reclaim policy](https://kubernetes.io/docs/concepts/storage/persistent-volumes/) and report retained backing disks separately. Removing a claim does not always erase the disk.

## First acceptance tests

Run the same cases on a Pod and a VM with a scripted agent.

- Disconnect a client during a build, reconnect, interrupt the build, and continue in the same workspace.
- Stop a persistent workspace with a dirty checkout. Restart after the source branch advances and verify that the original edits remain.
- Finish an ephemeral run. Verify the published patch remains accessible after cleanup. Fail the upload and verify the recovery hold.
- Race a restart against expiry and restart the controller mid-cleanup. Verify exactly one outcome and no duplicate compute.
- Lose contact with a node and verify a replacement cannot write to the same volume until the original writer is isolated.

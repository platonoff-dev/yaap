# yaap

Yes, yet another agenting platform

## Vision

yaap is a self-hosted platform for running AI agents on software engineering tasks. You choose where the work runs, what each agent can access, and which models it uses.

The goal is to make it easy to:

- **Configure sandboxes.** Define the tools, files, and permissions an agent needs and reuse that setup across tasks.
- **Schedule work across machines.** Send tasks to machines with the right resources and track where each task is running.
- **Let agents talk to each other.** Agents can ask each other questions, share findings, and hand off work with enough context to continue.
- **Mix model providers.** Choose a model for each agent so agents using different providers can work together.

For example, you could ask one agent to implement a change in a sandbox on your workstation. A second agent using another provider could run tests on a more powerful machine and send failures directly back to the first agent. You could follow the conversation and inspect the resulting change.

## First task — define the architecture

Trace that example from the initial request to the finished change. Identify the smallest set of components needed to make it work and describe what each one owns.

The first design should answer these questions:

- How does a task reach a suitable machine, and what happens if that machine goes offline?
- Who creates and cleans up sandboxes, and how are access limits enforced?
- How do agents exchange messages, code changes, and test results across machines?
- What can different model providers share through a common interface, and where do their capabilities differ?
- What state needs to survive a restart, and how can a person inspect or stop a run?

Capture the answers in a short design document with a component diagram, a walkthrough of the example, and a proposed scope for the first working version.

Start with the [workspace infrastructure proposal](docs/workspaces.md). The [earlier two-agent walkthrough](docs/architecture.md) explores the layers above it.

[Existing platforms and reuse options](docs/reuse.md)

[Local k3s + Agent Sandbox setup](docs/local-setup.md)

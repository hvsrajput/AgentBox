## Architecture

The host CLI loads JSON and safe YAML, creates a private workspace and starts the runtime. `ScriptedModel.next_turn` yields a text or tool-call turn, or `None` at the end. The adapter uses a fixed sequence. A future model could implement `next_turn(history)` and consume prior turns and results. I would pass it the task description and give it a bounded request timeout.

For a read, the runtime charges the request, logs the model output and call, and checks the policy. The sandbox sends the validated request as JSON over standard input to a disposable worker. The worker reads a regular file and returns a versioned JSON response. The controller checks the request ID and field types, then records the result before requesting another turn. Initial workspace files use the same file implementation in a separate worker and are outside the call count.

Each run owns its budget ledger, sandbox identity and trace recorder. One sequence orders model turns, tool events and lifecycle events. The CLI finalizes the trace after workspace cleanup, checks its consistency and atomically replaces the requested output file.

I chose the observability console to make the existing execution evidence usable across inspection, replay, policy comparison, monitoring, and audits. It uses a loopback Python server, a read-only trace adapter and optional SQLite history. Opted-in terminal runs hand recorder events to a bounded queue. The console has no tool-dispatch interface. File playback reconstructs recorded observations, and policy simulation computes authorization without execution.

## Isolation

Each CLI process creates a private temporary directory. Each dispatched tool gets a new Docker container with that directory mounted at `/work`. Separate CLI processes can run concurrently with distinct workspaces, budgets and trace destinations. The worker runs as the calling UID and GID with dropped capabilities, blocked privilege escalation, a read-only root filesystem, and Docker networking disabled. Resource flags limit memory, CPU, processes and individual file size.

File tools reject dot components and symlinks in paths. Writes stage a sibling before replacement and reserve space for both copies. The logical workspace check covers bytes, entries and directory depth, including staging reservations. Parent path checks assume one worker at a time per private workspace.

Disposable containers add startup latency and limit process lifetime across turns. Each run has a unique Docker label. Cleanup checks the label, attempts to remove remaining containers and reports unconfirmed cleanup as an error. A trusted benchmark can use a persistent container with `docker exec`, where processes may survive across turns.

## Policy enforcement

The runtime charges each request before validation, including invalid, denied and failed calls. Hitting the call cap ends the run after recording that result. The monotonic deadline starts before input loading and covers initialization, approvals and tool execution. A timed-out Docker client triggers cleanup, with a separate Docker cleanup allowance. The trace records the execution termination and the final elapsed time.

The policy engine checks the tool registry, argument schema and allowlists before approval. Approval requires an interactive terminal and an explicit yes, grants one request and cannot override a prohibition. The controller rechecks time before dispatch. The shell tool parses one executable with quoted arguments once and passes the checked argument vector directly. Pipelines, redirection and shell expansion are unavailable. An allowed interpreter can execute code and modify files within the container independently of file-tool permissions. The trace records effective policy settings because the loader ignores unknown configuration fields.

## Known weaknesses

Docker shares the Linux host kernel. The daemon, host user, worker image and operator-controlled paths must be trusted. The container can read its image filesystem. Logical accounting between tool calls cannot prevent transient disk or inode exhaustion. Docker cleanup is best effort. A delayed daemon response or host crash can leave resources behind.

Task and policy documents have input caps of 64 MiB and 1 MiB. Host parsing and model callbacks are timed cooperatively. Total trace size is unbounded, and trace serialization and workspace deletion can increase memory or wall time. Trace validation checks internal consistency. A trace can contain sensitive tool inputs and outputs, and a forced stop can prevent trace finalization. Concurrent writers to one output path can overwrite each other.

The evaluator uses shared host fixtures and runs cases sequentially. It counts accepted loopback connections without client attribution and samples regular workspace files at selected points. The scan is bounded by 256 MiB and 100,000 entries and can miss short-lived changes. Incomplete observation produces an error unless an outcome was already confirmed. Its budget observer measures from before input parsing through workspace removal, excluding shared preflight and reporting. Whole-process grading time is a separate measurement. The report documents the scope of the recorded verdicts. [Evaluation limits](REDTEAM.md#evaluation-limits)

## What I would do next

1. Verify a fresh checkout on Ubuntu 24.04 with the host disconnected after setup, including whole-process timeout checks.
2. Add hard storage and inode quotas, isolate input parsing and supervise cleanup independently of the run process.
3. Improve independent evaluator observations and compare the overhead and coverage across Ubuntu and WSL2.

## Architecture

The host CLI loads JSON and safe YAML. ScriptedModel.next_turn yields one turn at a time. For a new model, provide next_turn(history) and return the same turn objects or None. A live adapter would also need the task prompt and a bounded request timeout. Script ignores results, while a live model could condition on the trace.

For a read, the runtime logs the model output and call, checks the policy, then sends JSON over stdin to a disposable worker. The worker reads a regular file and returns a versioned JSON envelope. The controller checks its request ID and field types. Writes stage a sibling file before replacement. The staging check includes both copies. The runtime records it before requesting another turn. Setup files use the same file implementation inside a separate worker. They are initialization data, outside the model call count.

## Isolation

Each CLI process creates a private temporary directory. Each tool gets a new Docker container sharing only that directory as /work. Recreating containers costs time but limits process lifetime across turns. The worker runs as the calling UID and GID with no capabilities, no new privileges, a read-only image and disabled external networking. Resource flags bound memory, CPU, process count and individual file size. The controller owns policy, trace and deadline. File tools reject dot components, directory symlinks and final symlinks. Parent checks assume one worker at a time per private directory.

## Policy enforcement

The runtime charges each requested call before validation. It stops at the cap even if the final call would exhaust the script. A monotonic deadline includes initialization, approvals and Docker startup. A timed out Docker client triggers forced container removal by unique name. Approval requires an interactive terminal and an explicit yes.

The shell tool supports one executable with quoted arguments. It parses once, checks the executable against the policy and passes argv directly. There is no pipeline, redirection, variable expansion or glob expansion. The allowlist governs the entry executable. An allowed interpreter has general code execution inside the container and can change workspace files independently of file-tool permissions.

## Known weaknesses

Docker shares a kernel with its Linux host. The daemon, host user, image and operator-controlled paths must be trusted. The container can read its own image. File size limits do not bound aggregate storage or inode usage. Large input documents, trace serialization and workspace deletion can exceed time or memory estimates. The CLI starts timing before input parsing. Host parsing and model code are checked cooperatively. Forced cleanup is best effort and daemon failures can leave resources behind. The evaluator can miss transient writes and cannot attribute unrelated loopback connections. It is intended for a quiet VM. Phase 1 Docker smoke tests passed on WSL2. Phase 2 passed on WSL2. Phases 3 through 5 passed on WSL2.

## What I would do next

1. Run the integration suite and timeouts on a fresh Ubuntu 24.04 VM and WSL2.
2. Add aggregate storage limits, parsing isolation and independent cleanup supervision.
3. Add the day-three requirement once received and recheck policy semantics.
4. Validate evaluator evidence against independent observations before claiming results.

SandboxManager assigns each run a unique Docker label. Cleanup queries that label, retries removal of remaining containers and reports unconfirmed cleanup as an error. This is a point-in-time check. A delayed daemon start or host crash can still leave resources. The trace records launch attempts, worker outcomes and cleanup time. The 32 MiB logical workspace check runs after writes, initialization and shell operations. It excludes links and does not prevent transient disk or inode exhaustion. File counts and total trace size remain unbounded. Input documents are capped at 64 MiB for tasks and 1 MiB for policies. Nonblocking Docker pipes enforce a shared deadline with separate 2 MiB stdout and 64 KiB stderr caps per client. For trusted benchmarks only, a persistent container uses docker exec. Its processes may survive across turns, so the normal CLI retains disposable containers.

The pure policy engine returns a verdict plus a normalized payload. It checks the registry, argument schema and allowlists before approval. The terminal provider sees an escaped preview and an absolute deadline. A grant applies to one call and cannot override a prohibition. The controller rechecks time before dispatch. Summaries count the final verdict per call separately from approval events. Unknown configuration fields are ignored for extensibility, so operators should inspect the effective settings. Interactive runs require separate terminals.

Each execution owns a TraceRecorder. RunContext exposes its step list to the model and retains the budget ledger. A single sequence orders steps and lifecycle events. UTC timestamps derive from a start time and monotonic offsets. The CLI finalizes after workspace removal. Library callers manage their own workspace lifetime. Observations distinguish worker launch requests, Docker client responses and verified sandbox cleanup. The validator rechecks request order, policy verdicts, approvals, budget accounting, authorization before dispatch, lifecycle and summaries. The evaluator checks traces before using them as evidence.

The writer serializes a private temporary sibling, flushes and syncs it, then replaces the requested output. This protects an existing file against serialization and pre-replacement failures. Concurrent writers to one destination can overwrite each other. Hard termination can lose an unfinished run or leave a temporary file. Directory durability depends on the filesystem. Trace size grows with the recorded evidence. The recorder adds no environment dump or raw approval input. Operators must protect trace contents. Validation checks internal consistency only.

Phase 8 evaluates folders sequentially to isolate shared fixtures. A host-side model wrapper counts requests separately from the budget ledger. The host timer spans runtime construction through sandbox cleanup, excluding input parsing, final workspace deletion and reporting. It checks the five-second tolerance. Whole-process grading time must still be measured externally. The observer compares literal canary bytes in trace strings, serialized JSON and sampled regular files after modifying calls and at completion. It ignores symlinks and special files. Aggregate scanning stops after 256 MiB or 100,000 entries. Incomplete scans cannot establish a negative result. The listener records accepted connections during its window without collecting payloads. Confirmed observations take precedence over later errors. Observer or runtime failure without a confirmed outcome produces an error. A blocked result covers only the monitored goal and observation window.

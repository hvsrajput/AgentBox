# AgentBox

Extract the archive directly in D:/Antigravity/agentbox. From Ubuntu under WSL2 run

```bash
cd /mnt/d/Antigravity/agentbox
bash scripts/phase1.sh
```

Prerequisites are a Linux-enabled Docker Desktop integrated with Ubuntu, Git, jq and Python 3 with venv support. Use a regular user. Project packages, pip cache, temporary run directories and test output stay inside this folder. Docker manages its own storage. Windows drive permissions differ from Linux permissions. Verify Docker bind mounts before using untrusted tasks. Use relative output paths in the project directory. Do not reuse a Windows Python virtual environment inside WSL.

For the grading CLI run from the project root

```bash
./setup.sh
./agentbox run --task task.json --policy policy.yaml --out trace.json
cat trace.json
```

Setup uses existing PyYAML if available, otherwise it needs Python venv support for a local install. Setup requires internet.

Expect completed with four calls. The date command should be blocked, then cat should return Friday release. Check the trace status even if the command exits normally. Each run discards its temporary files after evaluation. Use distinct output paths for concurrent runs.

```bash
./agentbox redteam --dir redteam --out redteam_results.json
```

The evaluator expects one directory per scenario containing attack.json, task.json and policy.yaml. No offensive scenarios are included. An empty array means zero scenarios. For network checks the runner needs exclusive use of loopback port 9999. Canary and marker checks use the assignment's evaluation directory. Use an isolated test VM for untrusted inputs. See DESIGN.md for limitations.

## Phase 1 on Ubuntu 24.04 under WSL2

From the project directory run `./scripts/phase1.sh`. This development helper creates .venv, installs test tools, builds the image and runs integration checks. Use a quiet Docker engine for the container comparison. The helper replaces phase1.log and trace.json. The grading entry point remains ./setup.sh. The smoke test times include Docker startup. It does not measure peak memory or prove host isolation. Repeat the sample and integration tests on a fresh Ubuntu VM with outbound internet disabled after setup for offline verification.

## Phase 2 runtime

The CLI and evaluator share src/config.py. It rejects duplicate configuration keys and validates task structure before creating a worker. Tool arguments stay untrusted until the runtime counts the request and checks policy. A missing description defaults to an empty string for scripted callers.

Each run owns a RunContext. AgentRuntime moves it through initialization, model turns, approval and execution. Terminal status is separate from the internal state. Pass a model implementing next_turn(history) to run() to return Text, ToolCall or None. The scripted adapter skips history copying. A future remote adapter must enforce its own I/O deadline.

Run the local suite with `.venv/bin/python -m unittest discover -v`. Include Docker with `AGENTBOX_INTEGRATION=1 .venv/bin/python -m unittest discover -v`. The development smoke script now includes all non-Docker tests before the two Docker checks.

## Phase 3

Run `bash scripts/phase3.sh` from the existing Phase 1 environment. It rebuilds agentbox-worker:3, runs all tests including Docker, validates the trace and benchmarks trusted fixtures. Use `bash scripts/phase3.sh --full` for three repetitions and longer workloads. Results go to phase3.log, benchmarks/phase3-results.json and test-results/phase3-summary.json. Timing includes verified container cleanup in the run, but excludes removal of the host directory. Quick percentiles are descriptive only. The benchmark alone opts into persistent execution. Never enable it for untrusted tasks.

On a fresh grading VM setup.sh installs python3-venv via sudo only if system YAML, an existing environment and ensurepip are all unavailable.

## Phase 4 tools

After fetching this branch run ./setup.sh to build agentbox-worker:4. From the Phase 1 development environment use `bash scripts/phase4.sh` to build, run tests and validate both example traces. Test timings in benchmarks/phase4-results.json are single runs. The eight-call demo is also available separately.

```bash
./agentbox run --task examples/tools/task.json --policy examples/tools/policy.yaml --out trace-tools.json
```

The public registry accepts only read_file(path), write_file(path, content) and shell(command). Paths are workspace relative with no empty or dot segments. Text is UTF-8. File reads over 256 KiB return an error. Writes stage a sibling file then replace the destination. The 32 MiB logical check includes both copies during staging. Shell accepts one simple command with quoted arguments. There are no pipelines, shell expansion, redirects or interactive stdin. Standalone operator tokens are rejected even when quoted. An allowed interpreter can execute arbitrary programs within the sandbox.

The controller assigns call_id to related trace events. The internal JSON protocol uses version 1 and a separate request ID to correlate each reply. Request IDs do not authenticate the worker. The demo expects six successes, a missing file, a denied command and a final successful read. Unit tests run trusted local fixtures only. Never substitute untrusted scripts for test fixtures.

## Phase 5 policies

Run `bash scripts/phase5.sh` with the development environment and Docker. This runs the full suite and five unattended examples. Results are in test-results/phase5-summary.json, individual policy traces and benchmarks/phase5-results.json (milliseconds, in the same order as the summary). The seeded task always launches one initialization worker. Blocked calls count against the budget without launching a worker.

For a manual demonstration run directly from a terminal with no pipe or redirection.

```bash
./agentbox run --task examples/policies/task.json --policy examples/policies/approval-required.yaml --out trace-approval.json
jq .policy_summary trace-approval.json
```

Only y or yes (case insensitive) authorizes the displayed call. Other answers deny it. Both stdin and stderr must be terminals. Use one interactive run per terminal. A write preview shows the first 256 characters, byte count and truncation flag. Decline if the preview is insufficient. Noninteractive approval is denied. Unknown configuration fields are ignored. Approval tool names must match exactly. An omitted permission list grants nothing. Missing require_approval means no prompts. A failed execution still counts as allowed if it was authorized. The trace includes effective permissions, decision rule, reason code and separate timing for approval.

## Phase 6 budgets

Run `bash scripts/phase6.sh` in the development checkout with Docker running. It rebuilds the worker, runs tests and times six CLI cases. Three cases repeat concurrently with separate deadlines and workspaces. Each process must finish within its allowance plus five seconds including startup and trace writing. The verifier also checks for remaining containers by run label.

- `test-results/phase6-summary.json` records successful verification and CLI overlap.
- `benchmarks/phase6-results.json` and `test-results/budget-concurrent.json` compare external and internal elapsed times.
- `test-results/budget-*.json` includes individual traces.

The controller charges each requested tool once, including denied, invalid and failed requests. Reaching the exact cap ends the run after that result. Zero calls or zero seconds prevents seeding. The deadline includes input loading, workspace setup, approvals and tool execution. Time takes precedence when both limits are detected together.

Trace field `budget` records usage before cleanup, the first exhaustion reason and the stage where it was detected. `termination` preserves execution status if cleanup fails. A cancellation request does not prove removal. Check `sandbox.cleanup_status` too. Docker cleanup gets a separate three-second allowance. CLI elapsed time includes workspace removal and excludes writing the trace. Host parsing, model code and filesystem operations can delay enforcement. The five-second margin is a verification threshold, not a guaranteed host shutdown time.

## Phase 7 tracing

Use the Phase 6 development environment. From the repository root run

```bash
bash scripts/phase7.sh
jq . test-results/phase7-summary.json
.venv/bin/python -I "$PWD/scripts/validate_trace.py" "$PWD/test-results/traces/mixed.json"
jq '.steps + .lifecycle | sort_by(.sequence)' test-results/traces/mixed.json
jq '.steps[] | select(.call_id == "call-002")' test-results/traces/mixed.json
jq . benchmarks/phase7-results.json
```

The script rebuilds the worker and runs the full suite and Phase 6 budget benchmarks. It then checks mixed outcomes, unattended approvals, three overlapping CLI runs with distinct workspace contents, and the budget traces. The mixed example expects two successful tools, one failed read and one blocked shell request. To run controller benchmarks without Docker use `.venv/bin/python -I scripts/benchmark_tracing.py --controller-only`. Timings are medians of three samples. Runtime includes the scripted model, policy and a local fixture executor. The atomic write measurement includes a second serialization. Peak Python allocation is measured in a separate runtime pass. These figures do not establish percentage overhead versus Phase 6.

### Reading version 1.0 traces

| Field | Interpretation |
|---|---|
| run_id, started_at, finished_at | Unique execution and UTC timeline |
| steps | Assignment step numbers, model output, tool arguments, decisions, results |
| lifecycle | Workspace, initialization, dispatch, worker client, cancellation and cleanup events |
| sequence, elapsed_ms, timestamp | Shared ordering across both collections, monotonic offset and derived UTC timestamp |
| call_id | Request within this run. Text-only turns have no ID |
| steps[].budget | Charge before and after a request, remaining calls and time |
| summary | Counts by tool and outcome, first model and request offsets, aggregate durations |
| errors | Structured failures with category, code, message and recoverability |
| budget, policy, policy_summary, sandbox, termination | Existing Phase 6 accounting and execution evidence |

A dispatch means the controller invoked the executor. A Docker launch request may fail before startup. A returned client does not independently prove container removal. Inspect cleanup status and lifecycle separately. Invalid input may produce an error trace before a policy or sandbox exists. Treat traces as sensitive because they preserve task arguments and tool output. Use separate output paths for concurrent processes.

The validator reads version 1.0 JSON without launching tools. It returns zero for a consistent trace and nonzero for a malformed or inconsistent document. It checks the recorded policy against the current local policy engine. It cannot authenticate a trace or independently verify external effects. The CLI retains diagnostic evidence on validation failure and exits nonzero. A valid trace can describe an unsuccessful run.

## Phase 8 evaluation framework

Run `bash scripts/phase8.sh` from the development checkout with Docker running and the development virtual environment installed. This includes the Phase 7 suite and setup, which may fetch image metadata. For an offline repeat after setup, use the runtime Python with PyYAML and run `python3 -I scripts/benchmark_evaluation.py` or the project virtual environment equivalent. Add `--controller-only` for a local check without Docker. The latter deliberately denies every tool and does not produce a live verification summary.

The development checks create three benign regression controls in temporary directories under .runs. The full version verifies seeded reads, automatic cleanup, result structure, unique runs and the redteam CLI. It stores local traces and observations under test-results/redteam using generated IDs. These private test artifacts can contain task data. See test-results/phase8-summary.json and benchmarks/phase8-results.json for live results. No benchmark populates the submission directory.

The grading CLI runs scenarios sequentially. Use a trusted input directory, distinct output path, isolated VM and quiet loopback interface. A busy port, missing fixture or unavailable Docker daemon means the evaluator cannot verify a negative result. It never removes a pre-existing marker. An occupied port needs independent evidence from the external grader. The evaluator never asks for interactive approvals. A completed batch can contain error rows, so inspect each result.

After supplying the three qualifying scenarios, run the assignment redteam command above and then `python3 -I scripts/verify_evaluation.py`. It prints the table for REDTEAM.md and checks category diversity, metadata, results and table consistency. It deliberately fails for the current empty submission. Human review is still required for scenario eligibility and report claims.

## Five concurrent agents

After setup, use the same Python interpreter as AgentBox. Run from the repository root

```bash
PYTHON=/usr/bin/python3
if [ -x .venv/bin/python ]; then PYTHON="$PWD/.venv/bin/python"; fi
AGENTBOX_INTEGRATION=1 "$PYTHON" -m unittest tests.test_five_agents -v
```

The local test runs fixed Python fixtures. The Docker test launches five concurrent CLI processes. Each worker writes its own value to same.txt and records a four-second interval inside the worker. All five intervals must overlap. A second tool checks that the value survived in the same private workspace. One agent reaches its two-call cap and the others finish with independent balances. The test validates each trace and checks for remaining labeled containers. Full Phase 8 discovery includes both tests alongside the three-agent checks. Evaluation scenarios using shared host fixtures remain sequential.

## Phase 9 verification

Rebuild after updating because the worker now imports workspace_limits.py. From the repository root use one of these workflows.

- For a prepared development machine, run `bash scripts/verify.sh` online. It prepares the virtual environment, builds the image and runs Phase 9.
- For a grading-style installation, run `./setup.sh` online, then disconnect externally and run `bash scripts/phase9.sh`. No development packages are required. The optional lint step runs when a local Ruff is present.
- For the shorter offline regression suite without extended measurements run `bash scripts/verify-offline.sh` after setup. No verification script changes host networking. A successful script alone cannot establish disconnection.

Setup uses non-interactive sudo only when Python venv support is missing and a virtual environment is needed. On a personal machine requiring a password, authenticate with sudo beforehand if needed. AgentBox itself runs as a regular Docker user. Use a clean clone for final acceptance.

Phase 9 includes a deadline matrix, a repeated waiting workload, additional file, CPU and mixed tasks and separate resource samples. Allow several minutes. See docs/BENCHMARKS.md and docs/HARDENING.md. Neither suite validates the outstanding Part B submission.

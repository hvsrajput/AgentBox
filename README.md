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

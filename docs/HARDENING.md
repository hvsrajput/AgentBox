# Defensive review

The review examined tree `134fbbc55b995dc8f46fa035bfce5e23bc26d4a8` on 21 December 2026. The findings below describe that earlier revision. The implementation notes describe the current tree.

## Historical baseline

Ruff E9, F63, F7 and F82 passed. Unittest discovery reported 334 tests in 13.920 seconds, with 324 passing and ten skipped. The historical review environment had no Docker. An earlier WSL2 waiting-workload benchmark recorded median batch times of 8.016 seconds for three agents and 8.920 seconds for five. The README reports the later WSL2 and native Ubuntu benchmark figures and current test counts. [Performance benchmarks](../README.md#performance-benchmarks) · [Testing](../README.md#testing)

## Findings register

| ID | Priority | Evidence and impact | Proposed change and regression check |
|---|---|---|---|
| A01 | P1 | In src/evaluator.py a controlled runner returning no trace with a simulated host interval of seven seconds and a one-second allowance yielded error only. The independently measured interval exceeded the six-second evaluation threshold. | Measure elapsed time even on exceptions. Retain independent evidence for confirmed violations, distinguish infrastructure failure before execution from agent time, and report missing traces. Test equality, excess, missing trace and setup failure. |
| A02 | P2 | In src/tracing/validator.py an otherwise valid zero-call run with a two-call, 30-second policy accepted three separate inconsistent edits. Remaining seconds 999, call utilization 99 percent, or termination overrun 123 seconds each produced an empty issue list. | Recompute derived values from the recorded limits, counts and distinct execution and total durations. Respect rounding, zero limits and cleanup time. Test each inconsistent field and valid traces. |
| A03 | P1 | Code review shows src/evaluator.py starts timing after parsing and workspace preparation. src/cli.py starts before parsing. Measured durations therefore cover different work. No live overrun established. | Align per-run timing boundaries and report external process time separately. Test slow input, worker timeout and cleanup without counting shared Docker preflight as agent execution. |
| A04 | P2 | setup.sh probes system yaml with different Python flags from the isolated launcher and only checks an existing virtual environment. A missing dependency can leave a partially prepared checkout unusable. No fresh VM reproduction yet. | Use the same isolated interpreter for checks and execution, restore missing project dependencies during setup only, and test repeated unattended setup. |
| A05 | P2 | src/workspaces.py measures logical bytes between operations. worker.py checks staging space but entry count and depth have no project limits. No hard aggregate storage quota demonstrated. | Measure normal workloads before choosing bounds. Add consistent traversal accounting and explicit failure reporting. Keep hard quota claims separate from logical checks. |

## Verification boundaries

The Docker-enabled suite exercises three- and five-worker overlap, workspace separation, resource limits and cleanup. The evaluator fixtures verify observer and verdict behavior on controlled inputs. The Part B report records the case outcomes and their observation limits. A physically disconnected fresh Ubuntu VM remains a separate verification environment. [Red-team report](../REDTEAM.md)

## Implementation and evidence

A01 and A03 share one measurement. Evaluation starts before input parsing. The budget observer finishes in a finally block after workspace cleanup, even if the runner raises. A failed preflight never starts the budget observation. Synthetic tests cover the missing trace, thrown exception, exact tolerance and input delay. Host time includes runtime overhead. A slow host cannot be distinguished from slow execution by a timer alone.

A02 validation uses the pre-cleanup execution duration for budget utilization and final elapsed duration for overrun. It checks three-decimal percentages and allows one microsecond of absolute clock arithmetic error. Regression cases include zero limits, invalid numeric types and contradictory totals.

A04 setup verifies that PyYAML comes from the project virtual environment and checks the pinned package versions. The launcher prefers that environment, and the smoke test invokes the launcher. Development tools are opt-in. A test with stand-in executables verifies dependency repair and repeat runs without installing system packages. Unattended sudo on a fresh VM with missing prerequisites remains unverified.

A05 uses shared accounting in the host and worker. Conservative initial bounds are 4,096 entries and 32 directory levels. Each file-tool write reserves staging capacity and missing directories. Symlinks count as entries without following their targets. A shell operation is checked after execution. These limits cannot prevent transient consumption during that operation. No filesystem quota is claimed.

The changes retained the command permissions, approval semantics and container resource flags. The application’s limitations are recorded in the design. [Design](../DESIGN.md#known-weaknesses)

## Independent Environment Verification

A fresh GitHub checkout on a second machine running Ubuntu 24.04.4 LTS passed the following checks.

| Check | Result |
|---|---|
| Initial setup | Installed dependencies, built the Docker worker image and passed the worker read, write, trace validation and cleanup checks |
| Repeat setup | Passed all nine setup stages |
| Sample execution | Completed with four charged calls, including one policy denial |
| Observability Console | Displayed recorded runs and saved evaluation results |
| Docker integration | All nine selected tests passed |
| Three-agent concurrency | 2.97 seconds of measured overlap |
| Five-agent concurrency | 3.94 seconds of measured overlap |

The overlap measurements came from the integration tests. The operator stopped the separate benchmark suite before it finished and shut down the console after inspecting the results. The full 443-test suite was not run on this machine.

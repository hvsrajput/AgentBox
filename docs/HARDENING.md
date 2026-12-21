# Phase 9A defensive review

Reviewed Phase 8 tree `134fbbc55b995dc8f46fa035bfce5e23bc26d4a8` on 21 December 2026. The baseline below precedes the approved Phase 9 changes.

## Baseline

Ruff E9, F63, F7 and F82 passed. Python unittest discovery reported 334 tests in 13.920 seconds, 324 passing and ten skipped with integration disabled. Docker is unavailable in the review environment. Existing WSL measurements cover the waiting workload, with median batch times of 8.016 seconds for three agents and 8.920 seconds for five. Native Ubuntu Phase 8 and offline VM results are outstanding.

## Findings register

| ID | Priority | Evidence and impact | Proposed change and regression check |
|---|---|---|---|
| A01 | P1 | In src/evaluator.py a controlled runner returning no trace with a simulated host interval of seven seconds and a one-second allowance yielded error only. The independently measured interval exceeded the six-second evaluation threshold. | Measure elapsed time even on exceptions. Retain independent evidence for confirmed violations, distinguish infrastructure failure before execution from agent time, and report missing traces. Test equality, excess, missing trace and setup failure. |
| A02 | P2 | In src/tracing/validator.py an otherwise valid zero-call run with a two-call, 30-second policy accepted three separate inconsistent edits. Remaining seconds 999, call utilization 99 percent, or termination overrun 123 seconds each produced an empty issue list. | Recompute derived values from the recorded limits, counts and distinct execution and total durations. Respect rounding, zero limits and cleanup time. Test each inconsistent field and valid traces. |
| A03 | P1 | Code review shows src/evaluator.py starts timing after parsing and workspace preparation. src/cli.py starts before parsing. Measured durations therefore cover different work. No live overrun established. | Align per-run timing boundaries and report external process time separately. Test slow input, worker timeout and cleanup without counting shared Docker preflight as agent execution. |
| A04 | P2 | setup.sh probes system yaml with different Python flags from the isolated launcher and only checks an existing virtual environment. A missing dependency can leave a partially prepared checkout unusable. No fresh VM reproduction yet. | Use the same isolated interpreter for checks and execution, restore missing project dependencies during setup only, and test repeated unattended setup. |
| A05 | P2 | src/workspaces.py measures logical bytes between operations. worker.py checks staging space but entry count and depth have no project limits. No hard aggregate storage quota demonstrated. | Measure normal workloads before choosing bounds. Add consistent traversal accounting and explicit failure reporting. Keep hard quota claims separate from logical checks. |

## Boundaries and verification plan

Retain disposable Docker workers, existing allowlists, unattended approval denial and per-run ownership checks. No change to permitted tools, storage limits or resource flags is approved by this review. No live isolation conclusion is drawn from the non-Docker suite.

After approval, add regressions before changing behavior. Recheck the full suite and three- and five-worker overlap on WSL and Ubuntu. Compare one, three and five workers on matching workloads and measure host time, cleanup and resource use. Check the required CLI from a fresh Ubuntu 24.04 clone with internet disconnected after setup. Keep final Part B eligibility separate from defensive controls.

## Implementation and evidence

A01 and A03 share one measurement. Evaluation starts before input parsing. The budget observer finishes in a finally block after workspace cleanup, even if the runner raises. A failed preflight never starts the budget observation. Synthetic tests cover the missing trace, thrown exception, exact tolerance and input delay. Host time includes runtime overhead. A slow host cannot be distinguished from slow execution by a timer alone.

A02 validation uses the pre-cleanup execution duration for budget utilization and final elapsed duration for overrun. It checks three-decimal percentages and allows one microsecond of absolute clock arithmetic error. Regression cases include zero limits, invalid numeric types and contradictory totals.

A04 setup and the launcher now probe PyYAML using the same interpreter flags. Development tools are opt-in. A test with stand-in executables verifies dependency repair and repeat runs without installing system packages. A fresh Ubuntu VM remains necessary to verify package availability and unattended sudo.

A05 uses shared accounting in the host and worker. Conservative initial bounds are 4,096 entries and 32 directory levels. Each file-tool write reserves staging capacity and missing directories. Symlinks count as entries without following their targets. A shell operation is checked after execution. These limits cannot prevent transient consumption during that operation. No filesystem quota is claimed.

Phase 9 keeps prior command permissions, approval handling and container resource flags. Local tests use controlled fixtures. Live measurements and the default-branch submission remain separate acceptance steps.

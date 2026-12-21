# Docker profile study

Use the same clean Git revision on WSL2 and native Ubuntu. Run from the repository root as a normal Docker user. Keep other workloads quiet and record Docker CPU and memory allocations. Run setup once per checkout.

```bash
./setup.sh
.venv/bin/python -I scripts/study.py run --repeats 1
.venv/bin/python -I scripts/study.py run --repeats 10
```

The default matrix runs five scenarios at one, three and five agents over ten repetitions. That is 150 batches and 450 CLI executions per machine. Each CLI has a 90-second external timeout. Even repetitions reverse the batch order. All repetitions count, including cold starts. Use the same options on both systems.

```bash
.venv/bin/python -I scripts/study.py run --scenarios onboarding --agents 1 --repeats 1
.venv/bin/python -I scripts/study.py run --scenarios workspaces --agents 3 5 --repeats 3
```

The study runs the defensive profile fixtures through the AgentBox CLI with closed stdin. Each invocation gets a distinct workspace. Checks include trace validation, Docker launch accounting and cleanup by label.

| Scenario | Expected outcome |
|---|---|
| onboarding | Fixed scripted read, denied write, unchanged reread |
| ci | Command denied, subsequent file read permitted |
| budget | Two denials exhaust the call cap before the next read |
| approval | Unattended write blocked, original text preserved |
| workspaces | Identical filenames retain distinct values. The first agent reaches its exact two-call limit. The other agents finish normally. |

These defensive tests do not populate Part B. Only the workspace fixture measures common worker overlap using a four-second wait. Other scenarios check CLI overlap. A failed case makes the study exit nonzero. Inspect the matching trace and cli.log in the printed report directory.

## Compare

Each run keeps its own evidence directory under `test-results/studies/`. Git ignores these generated reports. The latest finished run also replaces `wsl.json` on WSL2 or `native.json` on native Ubuntu, including a failed run or partial selection. Save both matching full reports before comparing.

```bash
.venv/bin/python -I scripts/study.py compare test-results/studies/wsl.json test-results/studies/native.json > comparison.csv
```

Negative time change means lower native median batch time. Batch time spans the earliest CLI start through the last CLI return and excludes the runner's subsequent validation. Throughput counts expected outcomes per second. P95 uses nearest rank, so at ten observations it equals the maximum. Standard deviation is the sample statistic. Failed batches are excluded from timing summaries. Comparison requires passing runs with matching selection, revision, repetitions and sampling settings.

Docker stats may miss short-lived workers. Inspect batches[].worker_samples for sampled CPU percentages and memory strings per worker. Empty samples mean unavailable data. Use --no-stats on both machines for a timing run without polling. Keep the raw reports alongside the CSV for context.

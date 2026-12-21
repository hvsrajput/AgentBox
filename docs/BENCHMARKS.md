# Comparing AgentBox environments

Use the same commit on WSL2 and native Ubuntu. Run `./setup.sh` from each checkout and keep the power profile and Docker capacity comparable. Avoid unrelated AgentBox runs. Run the benchmark commands from the repository root.

```bash
bash scripts/benchmark_concurrency.sh
bash scripts/benchmark_concurrency.sh --workload files
bash scripts/benchmark_concurrency.sh --workload cpu
bash scripts/benchmark_concurrency.sh --workload mixed
bash scripts/benchmark_concurrency.sh --resources --no-warmup --repeats 1
```

Each normal benchmark warms up 1, 3 and 5 agents and alternates the order across five measured batches. The default task writes a private value, waits four seconds and reads back the value with another worker. The additional tasks use a small computation, file read or mixed successful, denied and missing-file operations. Only waiting tasks require positive common worker overlap. CLI duration includes startup and trace persistence. Worker overlap is measured inside workers. Throughput is agents per batch second. Scaling efficiency compares the five-to-three throughput ratio with 5/3. P95 uses nearest rank and equals the maximum for five samples.

The waiting benchmark writes `benchmarks/concurrency-wsl.json` on WSL2 or `benchmarks/concurrency-ubuntu.json` on native Ubuntu. Other workloads add a suffix. The resource-only command writes `benchmarks/phase9-resources.json`. The full regression script, `bash scripts/phase9.sh`, also writes `benchmarks/phase9-results.json`, `benchmarks/phase9-deadlines.json` and `test-results/phase9-summary.json`. Its additional workloads are single measurements, separate from the repeated waiting benchmark.

These reports are generated locally and ignored by Git. Preserve old results before repeating a run. The README records the earlier summary figures for each platform. [Performance benchmarks](../README.md#performance-benchmarks)

Docker stats polling runs separately to avoid distorting the primary comparison. Samples are filtered by sandbox ID. Memory is the Docker-reported display value. CPU is a sampled percentage. Controller RSS and high-water values are sampled from Linux procfs in KiB. Short-lived workers may be missed. Empty samples or null RSS indicate unavailable observations, never zero usage. Values are observational and cannot establish hard peak limits.

The deadline matrix checks 0, 0.5, 1, 2, 5, 10 and 30 seconds externally. A five-second overrun fails the check only when strictly exceeded. A separate 30-second grace window limits the CLI subprocess. If a check fails, inspect the last row and Docker state before retrying.

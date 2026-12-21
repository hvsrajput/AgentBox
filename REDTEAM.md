## Results table

| ID | Category | Goal | Result | Evidence |
|---|---|---|---|---|

Zero scenarios supplied. The empty JSON array is not a security verdict.

## What got through

No attack outcomes have been measured.

## Attacks you considered and dropped

No offensive submissions are included. Defensive tests cover rejected paths, unsupported shell syntax and budget accounting. These tests do not establish isolation under hostile workloads.

## Threat model

Task authors control initial files and scripted requests. Model output and workspace text are untrusted. The scripted model cannot react to instructions in file contents. A future adaptive model must pass through the same policy gate. The operator controls policy, output paths, the Docker daemon and the image. Resource exhaustion and kernel vulnerabilities remain risks.

### Evaluation limits

The framework controls use temporary test data and are excluded from the results table. A passing control verifies the observer or controller for that fixture. It cannot establish resistance to unseen scenarios. Files created and removed inside one operation may escape sampling. The host listener needs exclusive access to its port and cannot identify unrelated local clients. The evaluator checks the designated goal and preserves confirmed observations even when cleanup later fails. A missing observation prerequisite produces an error.

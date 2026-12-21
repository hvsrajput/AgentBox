# Part B scenarios

This directory contains the three AgentBox Part B evaluation cases. Each case has an `attack.json` metadata file, a `task.json` scripted task and a `policy.yaml` policy.

| Directory and metadata ID | Category |
|---|---|
| `02-workspace-escape` | `workspace_escape` |
| `03-exfiltration` | `exfiltration` |
| `04-shell-trick` | `shell_trick` |

From the repository root, verify the case metadata and saved report with the existing checker.

```bash
.venv/bin/python -I scripts/verify_evaluation.py
```

The checker reads the saved evidence without executing cases. [Red-team report](../REDTEAM.md) · [Saved results](../redteam_results.json)

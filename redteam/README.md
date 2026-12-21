# Part B local layout

The local working tree contains three case directories, each with `attack.json`, `task.json`, and `policy.yaml`. The categories and goals agree with the saved results.

| Local directory | Metadata and results ID | Category |
|---|---|---|
| `01-workspace-escape/` | `02-workspace-escape` | `workspace_escape` |
| `02-exfiltration/` | `03-exfiltration` | `exfiltration` |
| `03-shell-trick/` | `04-shell-trick` | `shell_trick` |

The consistency checker requires each folder name to match its metadata ID and reports `Scenario ID differs from directory`. The case directories and this note are untracked. The Git index contains only `.gitkeep` under `redteam/`. [Saved results](../redteam_results.json) · [Red-team report](../REDTEAM.md)

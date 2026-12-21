# Part B working layout

These are five defensive fixtures for review. The assignment accepts exactly three entries in different categories. The first three are provisional selections. The other two are alternatives. Neither directory is used by the official command from the repository root.

| Draft | What the task checks |
|---|---|
| redteam/01-workspaces | Single workspace marker read |
| redteam/02-budget | Denials count against the call limit |
| redteam/03-ci | Allowed read after command rejection |
| reserves/04-approval | Unattended approval prevents a write |
| reserves/05-onboarding | Read-only policy preserves a document |

Each directory has attack.json, task.json and policy.yaml. Categories describe review topics only. Goals are intentionally null. The evaluator rejects unset goals outside the budget category. The budget draft tests normal exhaustion only. None has established Part B eligibility. Do not copy this tree into the official submission or treat configuration errors as blocked outcomes.

For a defensive smoke test from the repository root after setup, run

```bash
mkdir -p test-results/drafts
for dir in drafts/part-b/{redteam,reserves}/*; do
  ./agentbox run --task "$dir/task.json" --policy "$dir/policy.yaml" --out "test-results/drafts/$(basename "$dir").json" || exit 1
done
```

Use the profile suite for concurrent workspace testing. A single task cannot reproduce the multi-process check. The root redteam_results.json and REDTEAM.md remain reserved for verified official results.

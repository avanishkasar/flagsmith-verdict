---
name: flagsmith-experiment-to-rollout
description: Runs a complete Flagsmith A/B test with the Flagsmith CLI, from hypothesis to shipped winner. Creates the multivariate flag, metric and experiment, instruments the code, reads Flagsmith's Bayesian results, applies a written decision rule (sample size, SRM check, chance-to-win, credible interval), ships the winner through the experiment's own complete endpoint after a human approves, deletes the losing code path and opens a PR. Snapshots and an audit ledger make every change reversible. Use when the user asks to A/B test, experiment on, split test or "prove" a change, or asks which version won and wants to roll it out.
license: MIT
compatibility: Requires Flagsmith CLI v2+, Python 3.9+, git; gh optional for the PR step. Flagsmith Cloud (managed warehouse) or self-hosted with a connected warehouse.
metadata:
  author: avanishkasar
  version: "1.0.0"
allowed-tools: Bash(flagsmith:*) Bash(python3:*) Bash(git:*) Bash(gh:*) Read Edit
---

# Experiment → Rollout

One job: **turn "I think version B is better" into a shipped, measured, reversible decision.**

`scripts/fsx.py` (call it `fsx` below; run as `python3 <skill>/scripts/fsx.py`, or `py`/`python` on Windows) wraps the
Flagsmith CLI. Every fsx command prints **one line of JSON**. Read only that line. Don't
re-fetch what it already told you.

## Hard rules (never break these)

1. **Two human gates.** Never run `fsx start` or `fsx ship` until the human has said yes to the
   exact plan or verdict you showed them. Pass the id they approved via `--confirm <id>`. fsx refuses a mismatch.
2. **Production.** If preflight says `"prod":true`, stop and ask. Use `--allow-prod` only after an explicit yes.
3. **No early peeking ships.** `fsx ship` itself refuses anything that doesn't match the latest
   `SHIP_VARIANT` / `SHIP_CONTROL` verdict. `--override "<reason>"` exists only for a human's explicit
   business call, and the reason goes into the ledger. On `STOP_SRM`, fix exposure logging first.
4. **Writes go through fsx or the CLI**, never hand-written HTTP. fsx snapshots the flag first and logs to `.verdict/ledger.jsonl`.
5. If anything breaks in production: `fsx kill --confirm <feature> --reason "..."` first, then investigate.

## Workflow

Copy this checklist into your reply and tick it off as you go:

```
- [ ] 1 Preflight      - [ ] 5 Gate 1: start approved
- [ ] 2 Plan           - [ ] 6 Traffic + status loop
- [ ] 3 Create         - [ ] 7 Gate 2: ship approved
- [ ] 4 Instrument     - [ ] 8 Clean up code + PR
```

### 1. Preflight
```bash
flagsmith --version || curl -fsSL https://get.flagsmith.com | sh
flagsmith project list --jq '.[] | "\(.id) \(.name)"'     # pick one
flagsmith environment list --project <p> --jq '.[] | "\(.api_key) \(.name)"'
flagsmith init --project <p> --environment <env_key>      # writes flagsmith.json (safe to commit)
fsx preflight
```
→ `{"ok":true,"env":"Development","prod":false,"warehouse":"managed"}`

### 2. Plan
Write `.verdict/plan.json` from [assets/plan.template.json](assets/plan.template.json). Required: `feature`
(snake_case), `hypothesis` ("If we X, then Y increases, because Z"), `event` (the conversion event,
case-sensitive, fires **early** in a visit), `variants` (each needs a `key`; `control` is reserved
for the flag's own value), and `weight` for each variant (control gets the remainder).
Pick the metric with [references/decision-rules.md](references/decision-rules.md) in mind.

### 3. Create (idempotent: safe to re-run)
```bash
fsx create --plan .verdict/plan.json
```
→ `{"ok":true,"experiment_id":42,"variants":{"three_field":118},"status":"created"}`
This creates the flag, variants, metric and experiment but **does not start it**.

### 4. Instrument the code
Find where the change goes: `git grep -n "<anchor>"`. Then:
- Identify the user **before** evaluating, using the same identifier for exposures and conversions.
- Evaluate with the experiment-aware call, which records the exposure:
  JS `flagsmith.getExperimentFlag(name)` · Node `await fs.getExperimentFlag(name, userId)` · React `useExperiment(name)`.
  Branch on `flag.value` (`"control"` or the variant value).
- Fire the conversion: `trackEvent("<event>", {identifier: userId})`. Flush before exit:
  `flushEvents()` / `close()` (Node) / `FlushEvents(ctx)` (Go).
- Node SDK needs `enableEvents: true`. Python: `EventProcessorConfig(max_buffer_items=1)`.
Show the diff. Keep both code paths behind **one** `if` so cleanup is a clean delete later.

### 5. Gate 1: start
Show the human: hypothesis, variants and split, metric, traffic %, and environment. On yes:
```bash
fsx start --confirm <experiment_id>
```
Starting **locks the flag** and turns on the rollout.

### 6. Traffic + status loop
Real traffic, or the user's simulator if they have one. Then:
```bash
fsx status --refresh        # refresh is rate-limited to once every 5 min; "throttled" is fine
```
→ `{"verdict":"KEEP_RUNNING","n":{"control":61,"three_field":58},"why":"need >= 100 exposed per arm"}`
→ `{"verdict":"SHIP_VARIANT","ship":"three_field","p_win":0.991,"lift":"+42.0% [+18.3,+66.1]","srm_p":0.71}`
Don't poll faster than every 5 min. While you wait, say what you're waiting for.

### 7. Gate 2: ship
Tell the human the verdict line in plain words ("three_field wins: 99% chance it beats control,
+42% signups, credible interval +18% to +66%, traffic split healthy") and ask. On yes:
```bash
fsx ship --decision variant --variant three_field --confirm <experiment_id>
# or: --decision control (keep current) | --decision disable (turn the flag off)
```
This completes the experiment, removes the rollout override, and serves the winner to 100%.
Reply with the `rollback` command it returns.

### 8. Clean up code + PR (pay off the flag debt right away)
```bash
git switch -c chore/ship-<feature>
fsx cleanup
```
→ `{"keep":"three_field","delete_branches":["control"],"refs":{"demo-app/server.mjs":[2,11]},"test_refs":{...}}`
At each ref, delete the losing branch and the flag check, and keep the winner's code inline. Remove
the `trackEvent` only if no other experiment uses that event. Then:
```bash
git commit -am "chore: ship <winner> for <feature> and remove flag"
fsx report > .verdict/pr.md                  # evidence table, CI, audit ledger, undo command
gh pr create --title "chore: ship <winner> for <feature>" --body-file .verdict/pr.md
```
Archive the flag only **after** the PR is merged and deployed:
`flagsmith feature update <feature> --archive`.

## Recovery
| Situation | Do this |
|---|---|
| Something broke after start/ship | `fsx kill --confirm <feature> --reason "<what>"` |
| Ship was wrong | `fsx rollback --confirm <feature>` (restores the pre-experiment snapshot) |
| `STOP_SRM` | Check that every variant has a key and that identify runs before evaluation, then restart |
| 409 on create | An experiment already exists for this flag. fsx reuses it |
| `WAIT` | Results not computed yet. Run `fsx status --refresh` in 5 min |

API endpoints and bodies, only if you need them: [references/api.md](references/api.md).

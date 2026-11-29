# Results: signup form, 3 fields vs 6 fields

Live run on Flagsmith Cloud (managed warehouse), project 57054, environment *Development*,
experiment **#2367** on flag `signup_form_length`, 29 Nov 2026.

## Hypothesis
If we cut the signup form from 6 fields to 3, signups per visitor go up, because every extra
field adds friction before the user has seen any value.

## Setup
| | |
|---|---|
| Versions | `control` = 6 fields · `three_field` = 3 fields (multivariate flag, 50/50) |
| Metric | `signup_completed`, occurrence, direction up |
| Exposure | `getExperimentFlag("signup_form_length", uid)` in `demo-app/server.mjs` |
| Conversion | `trackEvent("signup_completed", {identifier: uid})` on form submit |
| Traffic | `simulate.mjs`: 1,531 simulated visitors over real HTTP through the app (the rules allow simulated traffic) |
| Behaviour model | each field keeps 90.5% of visitors, 27% intent → expected 14.8% vs 20.0% (+35%) |

## What Flagsmith's Bayesian engine reported (via `fsx status --refresh`)
```json
{"n":{"control":823,"three_field":783},"rate":{"control":0.1179,"three_field":0.2043},
 "srm_p":0.3196,"leader":"three_field","p_win":0.9998,"lift":"+73.4% [+33.0,+113.7]",
 "verdict":"SHIP_VARIANT","ship":"three_field"}
```
(n includes 8 probe visits made before the simulator ran.)

## Reading it
- **Split is healthy:** SRM p = 0.32, nowhere near the 0.01 alarm, so exposures were logged evenly and the numbers can be trusted.
- **The winner is clear:** a 99.98% chance the 3-field form beats 6 fields. The 95% credible interval for the lift is +33% to +114%, entirely above zero, so the decision rule says ship.
- **Honest caveat:** the true modelled lift is +35%. The observed +73% is high because control came in below its expected 14.8% (sampling noise at about 800 per arm). The interval still contains the true effect. This is exactly why the rule ships on the **lower bound** of the interval, not the point estimate.
- **Decision:** after human approval, `fsx ship --decision variant --variant three_field` completes the experiment and serves 3 fields to everyone. Then the skill deletes the 6-field branch and opens a PR.

## Lifecycle self-test (all on live Flagsmith)
A throwaway flag `verdict_selftest` (experiment #2384) went through create → re-create
(idempotent, reused) → start with a wrong confirm id (**refused**) → start → ship variant `b`
(flag served `b` at 100%) → kill (flag off) → rollback (restored `enabled=true`, `b` weight 0:
the exact pre-experiment state) → archive. The prod gate was also tested: preflight on the
*Production* environment returns `"prod":true`, and writes there need `--allow-prod`.

## Shipped
After approval, `fsx ship --decision variant --variant three_field --confirm 2367` completed the
experiment. Flagsmith now reports "three_field rolled out to everyone" (flag weight 100%).
`fsx cleanup` found the code references, and the skill opened
[PR #2](https://github.com/avanishkasar/flagsmith-verdict/pull/2), which deletes the 6-field branch and
the flag check, with the evidence and audit ledger in its body.

## Token count of the demo run
| What the agent reads | chars | ≈ tokens |
|---|---|---|
| SKILL.md (loaded once) | 7,089 | 1,773 |
| All 6 fsx outputs (preflight, create, start, status, ship, cleanup) | 1,226 | 307 |
| **Total for the whole job** | **8,315** | **≈ 2,079** |

The decision step alone: reading raw results + experiment + feature through `flagsmith api` is
3,008 chars, *and* the agent still has to do the statistics and the SRM check itself.
`fsx status` returns the decision in about 300 chars (**~10× smaller**), with the reasoning already done.

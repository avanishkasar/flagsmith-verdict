# Decision rules

`fsx status` applies these in order. The first match wins. Change the thresholds with env vars.

| # | Condition | Verdict | Env var |
|---|---|---|---|
| 1 | SRM p-value < 0.01 | `STOP_SRM`: the split is broken, the results can't be trusted | `FSX_SRM_ALPHA` |
| 2 | Any arm < 100 exposed identities | `KEEP_RUNNING` | `FSX_MIN_N` |
| 3 | Best variant: chance-to-win ≥ 0.95 **and** 95% CI lower bound > 0 | `SHIP_VARIANT` | `FSX_P_WIN` |
| 4 | Every variant: chance-to-win ≤ 0.05 **and** CI upper bound < 0 | `SHIP_CONTROL` | |
| 5 | Otherwise | `KEEP_RUNNING` | |

Why both chance-to-win **and** the CI: a 95% chance to win with a CI of [-0.5%, +40%] can still
lose money. Requiring `ci_low > 0` means the downside is credibly positive too.

Why SRM comes first: if the traffic split is wrong (e.g. one variant drops exposures because
it has no key), every other number is biased. Flagsmith computes `srm_p_value` once there's
enough traffic. Before that, fsx runs its own chi-square check against the planned split.

## Choosing the metric
- Pick an event that fires **early** in a visit (a click, a first action). A short experiment can't wait for retention.
- One primary metric. Use `direction: "down"` for things that should go down (errors, drop-offs).
- The event name must match the code exactly. It's case-sensitive.

## Sample size rule of thumb
To detect a relative lift `L` on base rate `p` with about 80% power, each arm needs roughly
`16 · p(1-p) / (p·L)²` identities. Example: p=0.12, L=0.3 → ≈ 1,000 per arm.

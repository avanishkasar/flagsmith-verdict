# Verdict: hypothesis to shipped winner, with a human in the loop

[![ci](https://github.com/avanishkasar/flagsmith-verdict/actions/workflows/ci.yml/badge.svg)](https://github.com/avanishkasar/flagsmith-verdict/actions/workflows/ci.yml)

> An Agent Skill that takes a coding agent through a **whole Flagsmith experiment** with the
> Flagsmith CLI: design → flag → metric → experiment → instrument → read Bayesian results →
> decide → human approves → ship the winner → delete the dead code → PR. Every step is reversible.

**▶ Demo video (2:41): https://youtu.be/ftsmeL0UTpo**

Built for **Toggle Wars** (WeMakeDevs × Flagsmith). Entered in:
**Track 04 Agent Skills** · **Track 02 AI Agents & Feature Flags** · **Track 01 Test Something Real**.

| | |
|---|---|
| Skill | [`skills/flagsmith-experiment-to-rollout/`](skills/flagsmith-experiment-to-rollout/SKILL.md) (Agent Skills spec) |
| Engine | [`scripts/fsx.py`](skills/flagsmith-experiment-to-rollout/scripts/fsx.py): stdlib Python, the CLI is its only transport |
| Real experiment | [`demo-app/`](demo-app): signup form, **3 fields vs 6 fields**, tracked by `signup_completed` |
| Results | [`docs/RESULTS.md`](docs/RESULTS.md) · audit trail [`docs/ledger.sample.jsonl`](docs/ledger.sample.jsonl) |
| Cleanup PR the skill opened | [#2: ship `three_field`, remove the flag](https://github.com/avanishkasar/flagsmith-verdict/pull/2) |
| Demo video | [youtu.be/ftsmeL0UTpo](https://youtu.be/ftsmeL0UTpo) · sources in [`video/`](video): scenes, narration, frame-exact renderer (`build.py`) |

## The problem

Agents can already flip a flag. The hard part of experimentation isn't creating the flag. It's the
**decision**: when is the result real, who signs off, and what happens to the losing code
afterwards. Teams stop experiments early on a lucky streak, miss broken traffic splits, and leave
dead `if (variant === ...)` branches in the code forever. Verdict encodes that judgment into a skill.

## How Flagsmith does the real work

| Step | Flagsmith piece | How |
|---|---|---|
| Flag + versions | Multivariate flag, keyed variants | `flagsmith feature create`, `feature variant add --key` |
| Metric | Experiment metric on a conversion event | `flagsmith api …/experiment-metrics/ --input -` |
| Experiment | Experimentation (Beta), Bayesian engine | `…/experiments/` → `start/` |
| Exposure + conversion | Node SDK `getExperimentFlag` + `trackEvent` | `demo-app/server.mjs` |
| Verdict | `results.payload`: `chance_to_win`, `lift`, `ci_low/ci_high`, `srm_p_value` | `fsx status` |
| Ship | `experiments/<id>/complete/` with `rollout_decision` | `fsx ship`: serves the winner, removes the override |
| Kill switch / undo | Flag toggle + pre-change snapshot | `fsx kill`, `fsx rollback` → `flagsmith flag update` |

The `complete` endpoint with `rollout_decision` and the shape of the results payload came from
reading Flagsmith's open-source API (`api/experimentation/views.py`). They aren't in the public docs yet.

## Where the agent stops and asks (safety)

1. **Gate 1 (start):** starting locks the flag. `fsx start` requires `--confirm <experiment_id>`, the id the human approved.
2. **Gate 2 (ship):** `fsx ship` needs the same token **and is refused in code** unless it matches the latest `SHIP_*` verdict. A human override is possible (`--override "<reason>"`), and the reason is written to the ledger.
3. **Production:** an environment named prod/production/live is refused without `--allow-prod`.
4. **Decision rule** ([decision-rules.md](skills/flagsmith-experiment-to-rollout/references/decision-rules.md)): SRM check first, then ≥100 per arm, then chance-to-win ≥95% **and** CI lower bound > 0.
5. **Snapshot before every write**, append-only **ledger** (`.verdict/ledger.jsonl`) with the undo command, and the ledger goes into the PR body.
6. Demo app falls back to `control` if Flagsmith is down or slow (5 s timeout, retries).

## Token efficiency

Every `fsx` command prints **one line of JSON**. CLI reads use `--json --jq`. API reference
material sits in `references/` and is loaded only when needed (progressive disclosure).
SKILL.md is ~1.8k tokens, and the six fsx outputs of a full run (preflight → cleanup) add ~310 more (**≈2.1k tokens for the whole job**). Details in [docs/RESULTS.md](docs/RESULTS.md).

## Tests

`python -m unittest discover -s tests -v` runs 15 offline tests against a **fake Flagsmith CLI**
that records every call. They cover the decision engine (SRM, sample size, CI-crosses-zero,
ship-control) and every safety gate: a wrong `--confirm` makes **zero** Flagsmith calls, shipping
the loser is refused, an override is logged, production is refused, and keyless variants are
rejected. The tests also check SKILL.md against the Agent Skills spec. CI runs them on Ubuntu and
Windows with Python 3.10 and 3.13.

## Setup

```bash
# 1. Flagsmith CLI v2
curl -fsSL https://get.flagsmith.com | sh            # macOS/Linux
irm https://raw.githubusercontent.com/Flagsmith/flagsmith-cli/main/install.ps1 | iex   # Windows
flagsmith login                                      # or FLAGSMITH_API_KEY=<admin key>

# 2. Install the skill (Claude Code; any Agent-Skills agent works)
npx skills add avanishkasar/flagsmith-verdict        # or copy skills/* into ~/.claude/skills/

# 3. Demo app
cd demo-app && npm install
cp ../.env.example ../.env    # FLAGSMITH_SERVER_KEY=ser.xxx (Environment settings → SDK keys)
npm start                     # http://localhost:3000
```

Then ask your agent: *"A/B test a 3-field signup form against the current 6-field one and ship
whichever wins."* Manual equivalent:

```bash
S=skills/flagsmith-experiment-to-rollout/scripts/fsx.py
flagsmith init --project <id> --environment <env_key>
python3 $S preflight
python3 $S create --plan skills/flagsmith-experiment-to-rollout/assets/plan.template.json
python3 $S start --confirm <experiment_id>          # after the human says yes
(cd demo-app && npm run simulate)                   # 2,000 visitors through the real app
python3 $S status --refresh
python3 $S ship --decision variant --variant three_field --confirm <experiment_id>
```

## The Track 01 experiment

- **Hypothesis:** cutting the signup form from 6 fields to 3 raises signups per visitor, because each extra field adds friction before the user has seen any value.
- **Versions:** `control` (name, email, password, company, title, phone) vs `three_field`, 50/50.
- **Metric:** `signup_completed` (fires within seconds of a visit, so a short hackathon window still gives data).
- **Traffic:** simulated, which the rules allow. `simulate.mjs` sends real HTTP visits through the app, so exposures and conversions go through the production SDK path. The behaviour model is stated in the file (each field keeps 90.5% of visitors), so the expected effect is known in advance and we can check the engine found it.
- **Result (live, experiment #2367):** 20.4% vs 11.8% signup rate, **99.98% chance to win**, lift +73% (95% CI +33% to +114%), SRM p = 0.32 → `SHIP_VARIANT`. Full write-up: [docs/RESULTS.md](docs/RESULTS.md).

## Project layout

```
skills/flagsmith-experiment-to-rollout/
  SKILL.md                 workflow, hard rules, recovery table
  scripts/fsx.py           preflight/create/start/status/ship/kill/rollback/cleanup/report/tokens
  references/api.md        experimentation endpoints + bodies (loaded on demand)
  references/decision-rules.md
  assets/plan.template.json
demo-app/                  server.mjs (Node SDK, events on) + simulate.mjs
tests/test_fsx.py          offline tests with a fake CLI (CI: .github/workflows/ci.yml)
```

## License
MIT

# Demo video script (aim for 3 to 4 minutes)

Record with OBS or the Windows Game Bar (Win+G). Use a 1080p screen, a big terminal font, and a dark theme.

**0:00 to 0:25, the problem** (face or slide)
"Agents can flip feature flags. But the hard part of an A/B test is the *decision*: is the result
real, who signs off, and who deletes the losing code? Verdict is an Agent Skill that takes a coding
agent through the whole Flagsmith experiment, from hypothesis to shipped winner, with two human
approval gates and an undo for every change."

**0:25 to 0:50, the skill**
Open `skills/flagsmith-experiment-to-rollout/SKILL.md`. Show the hard rules and the 8-step checklist.
Say: "Built on the Flagsmith CLI. Every step prints one line of JSON. The whole job costs about 1.9k tokens."

**0:50 to 1:30, the app and the experiment**
`npm start` in demo-app, then open localhost:3000 in two browsers (normal and incognito) to show
6 fields vs 3 fields. Open the Flagsmith dashboard → Experiments → #2367: hypothesis, metric, 50/50 split.

**1:30 to 2:30, the agent run** (Claude Code in the repo)
Prompt: *"Check experiment signup_form_length and ship it if it has won."*
Show the agent running `fsx status --refresh`, which prints `SHIP_VARIANT, p_win 0.9998, lift +73% [+33,+114], srm_p 0.32`.
Show the agent **stopping to ask you**. You answer "yes". It runs
`fsx ship --decision variant --variant three_field --confirm 2367`.
Refresh the dashboard to show the experiment completed, then reload the app to show everyone gets 3 fields.

**2:30 to 3:10, safety**
- Run `fsx start --confirm 1` → `approval mismatch` (refused).
- Run `FLAGSMITH_ENVIRONMENT=<prod key> fsx preflight` → `"prod":true`.
- Show `.verdict/ledger.jsonl` and `fsx rollback --confirm signup_form_length`.

**3:10 to 3:40, cleanup + close**
The agent deletes the 6-field branch, runs `git commit` and `gh pr create` with the ledger in the PR body.
Close: "Hypothesis to shipped winner to dead code removed, with a human in the loop and an undo button. Verdict."

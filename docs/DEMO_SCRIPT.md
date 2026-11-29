# Demo video

**Watch:** https://youtu.be/ftsmeL0UTpo (2:41)

| # | Scene | What it shows |
|---|---|---|
| 1 | Intro | The problem: is the result real, who signs off, who deletes the losing code |
| 2 | The skill | The 8-step workflow with two human approval gates; ≈2.1k tokens per full run |
| 3 | The experiment | Signup form, 6 fields (control) vs 3 fields (`three_field`) |
| 4 | Dashboard | Flagsmith results for experiment #2367: 20.4% vs 11.8%, > 99% chance to win, +73.4% lift |
| 5 | Status | `fsx status --refresh` applies the decision rule: SRM, sample size, chance to win, CI lower bound |
| 6 | Gates | A wrong approval id and shipping the loser are both refused |
| 7 | Ship | `fsx ship` completes the experiment; Flagsmith rolls `three_field` out to everyone |
| 8 | Cleanup | `fsx cleanup` and [PR #2](https://github.com/avanishkasar/flagsmith-verdict/pull/2) remove the losing branch |
| 9 | Tests | 15 offline tests, CI on Ubuntu and Windows |
| 10 | Outro | Hypothesis → shipped winner → dead code removed |

Every terminal output and screenshot in the video comes from the live run on Flagsmith Cloud.
Narration: Kokoro-82M TTS, loudness-normalised to -16 LUFS. Render: `python video/build.py --voice-dir <wavs>`.

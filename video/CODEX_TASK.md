# UI task: demo video scenes + signup page redesign

Two deliverables. Touch nothing outside `video/` and `demo-app/server.mjs`.

## 1. Video scenes: `video/scenes/*.html`

Build **10 self-contained HTML pages**, one per scene. A headless Chrome (Playwright) opens each
page at **exactly 1920×1080** and renders it frame by frame for the scene's duration (7–24 s; the whole video must stay under 3 minutes) using a controlled clock: Playwright's fake timers drive `setTimeout`/`requestAnimationFrame`/`Date`, and every CSS/Web Animation is paused and seeked to the frame time. So:

- Drive all motion with CSS animations/transitions, the Web Animations API, `requestAnimationFrame` or timers. Never read wall-clock time any other way (no `performance.now()` loops), or that motion will stutter.

- Fixed 1920×1080 canvas (`html,body{width:1920px;height:1080px;overflow:hidden;margin:0}`). No scrollbars, no responsive breakpoints.
- Entrance animations start on load and **settle within 2.5 s**. Scenes are short (7–24 s), so stagger any sequential reveals to finish by 70% of the scene's duration. After that, use only subtle, slow
  motion (a gentle Ken-Burns zoom on screenshots, a soft glow). Nothing should loop visibly or flash.
- No user interaction, no `alert`, and no network calls except these CDNs: Tailwind
  (`https://cdn.tailwindcss.com`), Lucide (`https://unpkg.com/lucide@latest`), Google Fonts (Inter, JetBrains Mono).
- Load images from `../assets/<file>` (relative paths). Get terminal text with `fetch('../assets/<file>.txt')`.
  Pages are served over HTTP from the repo root, so fetch works.
- Visual style: dark, premium developer-tool aesthetic (near-black `#0a0a0f` background, one accent:
  emerald `#34d399` for wins, plus red `#f87171` for refusals only). Inter for text, JetBrains Mono for code.
  Big type: titles at least 72 px, body at least 34 px, since the video is often watched small.
  A small persistent footer on every scene: `Verdict · Flagsmith Experiment → Rollout skill` on the left,
  a scene progress indicator (`03 / 10`) on the right.
- No real people's faces, no logos other than text. Don't draw any Flagsmith or GitHub logo; plain text names are fine.

| File | Duration | Content |
|---|---|---|
| `01_intro.html` | 21 s | Title "Verdict". Subtitle "From hypothesis to shipped winner, with a human in the loop." Three questions appear one by one: "Is the result real?", "Who signs off?", "Who deletes the losing code?". Small chips: `Track 1 · Test Something Real`, `Track 2 · AI Agents`, `Track 4 · Agent Skills`. |
| `02_skill.html` | 24 s | "One Agent Skill, built on the Flagsmith CLI". An 8-step horizontal pipeline that lights up left to right: Preflight → Plan → Create → Instrument → **Gate 1: Start** → Status loop → **Gate 2: Ship** → Cleanup + PR. Mark the gates with a lock icon in a contrasting style. Side stat: "1 line of JSON per command · ≈2.1k tokens per full run". |
| `03_app.html` | 19 s | "The experiment: 6 fields vs 3 fields". Side by side: `../assets/app_six.png` labelled **control: 6 fields** and `../assets/app_three.png` labelled **three_field: 3 fields** (both are re-captured from your redesigned page at 1280 px wide, so roughly 16:10 landscape at 2× resolution; fit each to half the width, rounded corners, soft shadow). Below them: "Exposure: getExperimentFlag()  ·  Conversion: trackEvent('signup_completed')". |
| `04_dashboard.html` | 18 s | Screenshot `../assets/fs_analysis.jpg` (1563×784, the Flagsmith results page) on the right ~65%, slow zoom. On the left, three big stat cards counting up: **20.4% vs 11.8%** conversion, **> 99%** chance to win, **+73.4%** lift (95% CI +33% to +114%). Caption: "1,606 simulated visitors · real HTTP through the app". |
| `05_status.html` | 21 s | Terminal scene (see below) with `../assets/t_status.txt`. Next to it, a 4-row checklist that ticks in sequence: "SRM split healthy (p = 0.32)", "≥ 100 per arm", "Chance to win ≥ 95%", "CI lower bound > 0". Ends with a big badge `SHIP_VARIANT → three_field`. |
| `06_gates.html` | 19 s | Terminal scene with `../assets/t_gate.txt` (two refused commands, render the `"ok":false` lines in red). Caption cards: "Wrong approval id → refused before any API call" and "Shipping the loser → refused by code · override is logged". |
| `07_ship.html` | 13 s | Split: left is a terminal scene with `../assets/t_ship.txt`; right is screenshot `../assets/fs_completed.jpg` (Flagsmith now says "three_field rolled out to everyone"). Bottom chips: "snapshot before every write", "fsx rollback", "fsx kill". |
| `08_pr.html` | 9 s | Terminal mini-scene with `../assets/t_cleanup.txt` at the top, then screenshot `../assets/gh_pr.jpg` (the pull request) sliding in, with `../assets/gh_pr_diff.jpg` peeking behind it. Caption: "Losing branch deleted · evidence + audit ledger in the PR". |
| `09_tests.html` | 10 s | "Tested and verified". Big numbers: **15** offline tests (fake Flagsmith CLI), **4** CI jobs (Ubuntu + Windows × Python 3.10/3.13), **live** on Flagsmith Cloud, experiment #2367. A list of gate tests with green checks. |
| `10_outro.html` | 7 s | "Hypothesis → shipped winner → dead code removed." Then "Verdict" and `github.com/avanishkasar/flagsmith-verdict`. |

### Terminal scene (shared component: `video/scenes/terminal.js`)
Export a function `renderTerminal(el, text, opts)` that renders a macOS-style dark terminal window
(title "zsh: flagsmith-verdict"). For each line of `text`:
- Lines starting with `$ ` are commands: type them character by character (~28 ms per char) after a
  blinking prompt, then pause 400 ms.
- Other lines are compact JSON output: pretty-print it (`JSON.stringify(obj, null, 2)`) with
  syntax colours (keys in soft blue, strings in emerald, numbers in amber, `false`/errors in red).
  Reveal it instantly with a short fade. If it doesn't parse as JSON, print it as is.
- Long output must fit: auto-shrink the font (minimum 18 px) so the whole terminal fits its box.
- Total typing for one file must finish within 8 seconds.

### Quality bar (this is what makes it better than a slide deck)
- **Motion design, not slides.** Use one consistent easing (`cubic-bezier(.2,.8,.2,1)`), staggered reveals
  (60–120 ms), and real transitions between states: steps lighting up, numbers counting up, checks drawing in
  (SVG stroke-dashoffset).
- **Data viz drawn live.** In `04_dashboard`, also draw the credible-interval chart yourself as an SVG
  (control at 0%, three_field interval bar from +33% to +114% with the point at +73.4%), animating the bar out
  from 0. In `05_status`, the four checks tick in sync with the matching JSON keys highlighting in the
  terminal (`srm_p`, `n`, `p_win`, `lift`).
- **Gates feel like gates.** In `02_skill` and `06_gates`, gates are lock icons that shake and flash red on
  a refusal, then show a green unlock when approved (`07_ship` starts with the unlock).
- **Depth and polish.** Subtle noise or grid texture, glass cards (`backdrop-filter`), a soft emerald glow
  behind the winning numbers, 1px borders at `rgba(255,255,255,.08)`, 20–24 px radii, real drop shadows on screenshots.
- **Readable at 720p.** Nothing under 22 px. Highlight terminal JSON keys that matter; dim the rest to 55% opacity.
- **Continuity.** The same title position, footer and progress indicator on every scene, so cuts feel like one film.

## 2. Signup page redesign: `demo-app/server.mjs`

Redesign only the HTML that `page(variant)` and `done()` return. Keep the contract **exactly**:
- Same `FORMS` keys and fields, same `name` attributes, `required`, `method="post" action="/signup"`.
- The page must still render correctly for both `control` (6 fields) and `three_field` (3 fields).
- Keep the tiny `variant: <code>…</code>` debug line, but make it subtle.
- Tailwind via CDN, dark mode, Lucide icons, no other JS frameworks. A fictional brand "Acme Cloud"
  with a short value-prop column on wide screens (deploy in 60 s, free tier, SOC 2), and the form card
  on the right. It should look like a real, polished SaaS signup page.
- Don't change any server logic, imports, or the Flagsmith calls.

## After you finish
The screenshots in `video/assets/app_*.png` are regenerated from your new `page()` with `python video/capture_app.py`. Don't edit those PNGs by hand.

## Done when
- `python -m http.server` from the repo root serves `video/scenes/01_intro.html` … `10_outro.html`,
  and every one renders at 1920×1080 with no console errors.
- `node --check demo-app/server.mjs` passes.

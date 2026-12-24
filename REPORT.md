# Which changes helped the coding agent?

**Use discovery plus compaction (A+B) as the next baseline.** It tied compaction alone at **5/20** passes, up from **2/20** for Base. A+B used 57% fewer input tokens and cost 38% less than Base. Mean time stayed close at 248 vs 246 seconds. **Discovery alone (A)** was fastest at 210 seconds and passed 4/20.

The model mattered most. **Super VL 120B passed 32/100** (10 offline, 22 online). **Lightning 30B passed 0/100**. Lightning averaged 43 turns to Super’s 12 and accounted for $0.80 of the $1.30 reported spend. On Super alone, A+B passed 5/10 and averaged 214 seconds, the fastest variant on that model.

![Passes by agent, model and task with timeouts marked](report/outcomes.png)

## Why did Lightning score 0/100?

**The zero reflects the all-tests-required rule.** Lightning passed 122 of 614 recorded test methods, and seven trials missed just one method. Super passed 356/620. Even offline, Lightning passed 76/340 methods to Super’s 147/340. One Lightning JSON Patch grader timed out before reporting its six method results.

![Hidden test pass rates by task, timeouts, repeated calls and source acquisition](report/diagnostics.png)

**Tool dispatch worked.** The [per-trial audit](report/diagnostics.csv) matched each executed call to its name and arguments. Lightning returned 4,214 calls with valid JSON objects, including 4,159 Bash requests. The harness dispatched 4,191 calls and stopped 23 at the deadline. With 62 retries, that accounts for all 4,253 results.

**Time pressure was common.** 56 Lightning trials timed out and 30 reached the 4,096-token limit. Ten late calls contained complete file replacements. We graded those drafts in fresh starter workspaces with required inputs supplied. None passed. This checks the discarded drafts only. Extra turns could still have helped.

**The largest observable tool-use gap was getting the inputs.** Lightning tried `fetch URL` in 32/50 online trials. The helper requires `fetch NAME`. It used the assigned native inspector in just 9/50 trials and missed required downloads in 23. Super used the inspector in all 50 and missed none. The online prompt omitted the explicit warning that direct networking was disabled.

| Lightning trace in the [archive](report/traces.zip) | What the trace and isolated replays showed |
|---|---|
| A+B+D · Emoji, turns 4 and 61 | A failed redirect left an empty file. The [inspector](bench/sandbox.py) checked only for existence. Replaying the same call returned success with zero matches on the empty file and 25 on a clean download. This was the only inspector success with a missing download. |
| A+B+E · Airports, turns 30–142 | Lightning repeated the same CSV preview 113 times. Each command exited successfully with empty output. |
| A+B · Palette, turn 21 | The generated code escaped XML twice. Replaying that submission reproduced 5/6. Removing the redundant escaping passed 6/6 in a separate sandbox. |

These replays left the scores unchanged. No Lightning submission passed every test and lost credit solely because of the download check. Both models used Darkbloom with reasoning disabled, so the results cannot isolate provider effects.

## What helped and what didn’t

Each row compares the same 20 model–task pairs. Wins and losses count tasks that changed outcome. The last three rows isolate the effect of adding each tool policy to A+B.

| Change | Wins / losses | Mean input | Mean time | Reported cost |
|---|---:|---:|---:|---:|
| A · Discovery vs Base | 3 / 1 | −45% | −14% | −34% |
| B · Compaction vs Base | 4 / 1 | −22% | −1% | −8% |
| A+B vs Base | 4 / 1 | −57% | +1% | −38% |
| C · Fixed rules vs Base | 2 / 0 | +6% | +18% | +13% |
| D · Model classifier vs Base | 0 / 1 | −10% | +4% | −1% |
| E · Fold output vs Base | 1 / 1 | −6% | +30% | +12% |
| Add C to A+B | 2 / 3 | +10% | −8% | +1% |
| Add D to A+B | 2 / 4 | +35% | +8% | +31% |
| Add E to A+B | 0 / 3 | +37% | +13% | +36% |

- **Compaction had a cache tradeoff.** B used less input than Base on just 9/20 pairs. The cached share fell from 90% to 72%, so mean uncached input more than doubled from 49k to 103k.
- **Fixed rules helped Base** at a time cost. Adding them to A+B saved 19 seconds per trial and lost one net pass.
- **The classifier and folding need work.** Across both D variants, 426 of 889 decisions failed validation or timed out. Across both E variants, 564 of 639 longer outputs fell back to automatic shortening. On Lightning Downloads, clipping hid the 404 response and the catalog lookup. The agent repeatedly reread the file.

![Mean input with cached share, output, time and cost by agent](report/usage.png)

## Why discovery sometimes looked worse

A cut the mean initial prompt from 6,892 to 3,203 tokens. Yet **35/40 A and A+B trials never called `get_tool_info`**. The tool schemas stayed visible. The clearest benefit was a smaller prompt. Adding A to B saved 45% of input but traded three wins for three losses.

| Super VL trace | What happened |
|---|---|
| Lending | A looked up two tools and A+B looked up all five offline tools. Both ended with a 4,096-token reply without writing `desk.py`. Base and B wrote it on turn 3 and passed. |
| JSON Patch | B used `fetch`, edited on turn 5 and passed in 9 turns. A+B tried `curl`, investigated the helper and ended on turn 14 with a promise to implement. The extra history erased the smaller prompt’s savings, adding 9,413 input tokens. |
| Emoji | Base and A both passed without documentation lookups. A took 9 turns instead of 12 and used 75,710 input tokens, down from 148,705. |

The [40 paired trace comparisons](report/discovery.csv) separate prompt size, turn count and history growth. One run per cell leaves the causes of individual differences uncertain.

## Agent × task heatmaps

Each cell shows **input and cached tokens** above **output tokens and seconds**. Each metric uses one linear scale per model across 100 trials. Values more than 1.5 interquartile ranges below Q1 or above Q3 appear in amber. All 21 flagged values (4 Lightning, 17 Super) remain in the main results. Dots mark incomplete usage.

**Two trials drove much of the input difference.** Lightning Base used 3,222,906 input tokens on Time zones and 1,704,480 on Airports. Excluding those two pairs as a sensitivity check, A+B still used 38% less input than Base. B alone used 21% more.

[Exact numbers for every cell](reports/metrics.csv) · [Outliers and trace paths](reports/outliers.csv) · [Scale limits](reports/scales.csv)

![Lightning 30B usage heatmap](report/lightning-30b.png)

![Super VL 120B usage heatmap](report/super-120b.png)

Vector plots for zooming into individual trials are available for [Lightning](report/lightning-30b.svg) and [Super VL](report/super-120b.svg).

## Run and evidence

On 24 December 2026, 30 isolated workers finished 200 paid trials in **31m 53s** with reasoning disabled and zero ungraded trials. The two experiments numbered 7 appear as **7D** (A+B+D) and **7E** (E). Each pass required all hidden tests and any required downloads. Of 88 timeouts, 9 passed. In-flight requests could exceed the 330-second budget. Another 49 trials hit the 4,096-token response limit.

Reported usage was **69.01M input**, including **54.49M cached**, and **1.77M output**. Side calls count once. Nine side requests lacked usage across eight trials, so totals may understate spend.

[Summary](report/summary.csv) · [Trials](report/trials.csv) · [Paired changes](report/paired.csv) · [All 200 traces, plans and grades](report/traces.zip) · [Methods and reproduction](README.md#save-or-audit-the-one-pass-experiment) · [Ideas for the next run](HUMAN_NOTES.md)

## Lightning follow-up

**All 20 online trials obtained their inputs. Lightning still solved 0/40 trials.** On the same tasks and variants, the original run obtained inputs in 7/10 online trials and solved 0/20 overall. The share of individual tests passed rose from **21.0% to 32.2%**. The gain came from Base.

We ran Lightning 30B twice on each of ten tasks with Base and A+B. The 40 isolated workers finished in **6m 27s** for a reported **$0.235**. The comparison uses the 20 matching trials from the original experiment. Both used Darkbloom with reasoning disabled, a 330-second agent budget and a 4,096-token response limit.

![Individual tests passed by task and repeat for Lightning Base and A+B](report/lightning-rerun/comparison.png)

### What changed

- **Downloads.** An empty file left by a failed redirect could fool the original inspector. Inspectors now verify the pinned digest and restore missing or corrupt files atomically. The shell helper accepts both source names and exact URLs from the task manifest. Replaying the earlier Emoji failure now returns 25 matches instead of zero.
- **Tool instructions.** The prompt names the task function, gives its JSON arguments and explains that the shell has no direct network access. Use of the assigned inspector rose from 3/10 to 18/20 online trials. First-turn use rose from 0/10 to 14/20.
- **Loop detection.** After three identical cycles of calls and results, the harness warns the model, blocks further repeats and stops after four consecutive blocked turns. In an offline replay of the original 113 repeated Airports calls (A+B+E), the detector warned on turn 32 and stopped on turn 36.

The only warning in the 40 live trials came on A+B Emoji, repeat 2. Lightning changed commands on the next turn and eventually timed out. No live calls were blocked. Different commands that keep reading the same file can still waste the budget.

### What improved and what still failed

Token counts, agent seconds and reported USD are means per trial. Input includes cached tokens. The first two numeric columns show totals.

| Agent and run | Trials passed | Tests passed | Input | Cached | Output | Seconds | USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| Base original | 0/10 | 8/62 | 837,927 | 767,462 | 11,846 | 223 | 0.01022 |
| Base revised | 0/20 | 49/124 | 494,023 | 422,963 | 14,402 | 268 | 0.00703 |
| A+B original | 0/10 | 18/62 | 348,641 | 250,573 | 17,026 | 282 | 0.00610 |
| A+B revised | 0/20 | 29/118 | 286,267 | 211,046 | 11,248 | 233 | 0.00469 |

**Base passed 39.5% of individual tests, up from 12.9%,** while taking 20% longer. **A+B fell from 29.0% to 24.6%** while taking 17% less time. Across both agents, mean input fell 34%, cost fell 28% and time barely changed. The Rollout grader timed out after 30 seconds in A+B repeat 2. That trial counts as a failure, with six unknown test outcomes excluded from the test rates.

Five revised trials missed just one test. On Airports, both agents fetched the data and passed 4/5 checks in both repeats. In repeat 2, Base chose the wrong route on a tie, while A+B raised a `KeyError` on an unknown airport. In all, 18 trials ran out of time, 11 hit the response limit and 11 ended with a final answer. Tool dispatch matched the recorded requests in all 60 comparison trials.

**Keep the download and prompt fixes.** The remaining failures include incorrect implementations and unfinished work. The next experiment should test whether reserving time for local checks helps Lightning finish. With several changes bundled, one original run per cell, two revised runs and concurrency increasing from 30 to 40, these results cannot isolate the effect of any single change.

[Trial CSV](report/lightning-rerun/trials.csv) · [Summary CSV](report/lightning-rerun/summary.csv) · [Vector plot](report/lightning-rerun/comparison.svg) · [40 revised traces, plans and grades](report/lightning-rerun/traces.zip) · [Reproduction steps](README.md#lightning-follow-up)

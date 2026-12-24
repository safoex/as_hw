# Bash agent benchmark

The [minimal agent](bench/base.py) sends chat completions directly to OpenRouter. By default it loads [SKILLS.md](SKILLS.md) and keeps `bash` for editing, execution and fallback. The [paid benchmark report](REPORT.md) compares ten variants on two NVIDIA models. Earlier experiments have separate outputs.

Session where I worked: [https://chatgpt.com/s/cx_6b2d1c6186d0819188bbf6c4c8b0b891](https://chatgpt.com/s/cx_6b2d1c6186d0819188bbf6c4c8b0b891)
I rarely use AGENTS.md - models are evolving too quick. Only for bigger projects with certain rules or to exclude discovered model tricks e.g. "code content read in tests with AST to discover some path"   

## Start here

Use `uv` for the pinned Python 3.12 interpreter. The harness and tasks use the Python standard library. On macOS the harness uses `sandbox-exec`. On Linux it uses Docker, so first run `docker pull python:3.12.11-slim`.

```sh
./benchmark paid --plan
./benchmark tools
./benchmark verify
uv run --managed-python python -m unittest discover -s tests -v
```

These commands make no model calls. `verify` downloads the live resources, runs the unchanged starters with all required data and checks that every starter fails and every reference passes. Use `--suite offline` to verify without internet access.

Supply `OPENROUTER_API_KEY` in the environment or a local `.env`. Alternatively, pass `--key-file path/to/.env` or put the path to an existing dotenv file in `.key-file`. Both local files are ignored by Git. The harness reads only the named key and never sources shell code from these files.

<details>
<summary><strong>Paid benchmark</strong></summary>

The [launcher](bench/paid.py) runs **2 models × 10 agents × 10 tasks, once each, for 200 trials**. The first 30 jobs put three independent workspaces on each variant. Within each set of 20 jobs, every model sees every task once and uses every agent once. With a 330-second agent budget, seven full waves take 38½ minutes plus startup, grading and any request overruns.

```sh
./benchmark paid --plan
./benchmark paid --workers 30
```

The first command is local. The second starts or resumes the paid run, including incomplete and errored trials. It skips scored trials. A lock prevents duplicate runs. Code and configuration fingerprints protect existing results.

| OpenRouter model | Prompt cap per million | Completion cap per million |
| --- | ---: | ---: |
| [Nemotron 3.5 Lightning 30B](https://openrouter.ai/nvidia/nemotron-3.5-lightning) | $0.02 | $0.096 |
| [Nemotron 3.5 Super VL 120B](https://openrouter.ai/nvidia/nemotron-3.5-super-vl) | $0.06 | $0.35 |

Both use `reasoning.enabled=false` on all requests, including classification and folding. Nano Omni only had a [free route](https://openrouter.ai/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free) when the experiment was set up. Lightning replaces it for **every** paid variant. The guard stops new requests on authorization or billing failures, missing cost, changed model ID, repeated trial errors or when reported session costs reach the starting balance less $0.07 per worker. The reserve allows for concurrent requests. Other clients can spend from the account independently.

The [dashboard](results/once/comparison.html), [CSV](results/once/comparison.csv) and [Markdown](results/once/comparison.md) update during the run. Each variant has a plan, per-trial traces, and a result JSON after each grade. Per-variant `runs.csv` and `summary.json` are written when the pool finishes or pauses. Afterward, rebuild the comparison locally with `uv run --managed-python python -m bench.compare --results results/once`. The previous three-repeat run remains separate in `results/paid/`.

### Lightning follow-up

The original measured implementation is preserved in [49734fc](https://github.com/safoex/as_hw/tree/49734fc). Revised trials live under `results/lightning-rerun/` so their changed prompts and execution rules cannot overwrite the original data. Both agents get two repeats on each of ten tasks, with reasoning disabled and the original 330-second limit.

```sh
./benchmark paid --lightning-rerun --plan
./benchmark paid --lightning-rerun --workers 40
uv run --no-project --python 3.12 --with resvg-py==0.6.0 python -m bench.lightning_study --png
```

Only the second command makes model calls. To regenerate the [comparison](report/lightning-rerun/summary.csv) from the two published archives, run just the last command with `--from-archive`. This uses the same Lightning task and variant IDs in each archive. The reference has one trial per cell and the revision has two. The comparison keeps each trial once.

The revised prompt names the native function, shows its JSON arguments and states the network limits before the task. Online inspectors now check local files against the pinned source bytes. `fetch --ensure NAME` restores missing, empty or corrupt regular files atomically. Ordinary `fetch NAME` still writes to stdout. Only exact URLs in the task manifest work as aliases. Arbitrary URLs remain disabled.

After three identical cycles of one to four turns with unchanged tool results, the harness warns the model and blocks further calls from that cycle until a different action is taken. Four consecutive blocked turns end the trial with status `loop`. Grading still runs. This detects repeating outputs, including writes that already executed three times, and cannot guarantee that the underlying state stayed unchanged.

### Save or audit the one-pass experiment

```sh
uv run --managed-python python -m bench.archive --portable
uv run --managed-python python -m bench.study
```

The [archive writer](bench/archive.py) saves the plans, recorded attempts, grades and per-variant exports to `report/traces.zip` and checks each file against a SHA-256 manifest. The [analysis](bench/study.py) validates counts against traces and builds figures and CSVs under `report/`. To reproduce the assets elsewhere, extract the ZIP to an empty folder and run `python -m bench.study --results PATH_TO_FOLDER` from the repository. Neither command makes model calls.

The shared ZIP uses `--portable` to normalize macOS home and temporary directory prefixes in traces. The raw local results stay unchanged. Review any new traces before publication.

The [tool audit](report/diagnostics.csv) checks the sequence of requested calls against the commands and arguments recorded at dispatch. It accounts separately for late responses, read-only replays and ordinary retries. Method counts come from distinct top-level unittest results. A single method can contain many failing subtests. A missing method count means the grader did not provide a complete list.

To also rebuild the inline PNGs in [REPORT.md](REPORT.md), use the optional SVG renderer. Pass `--results PATH_TO_FOLDER` after `--png` when using an extracted archive.

```sh
uv run --no-project --python 3.12 --with resvg-py==0.6.0 python -m bench.study --png
```

The [Lightning](report/lightning-30b.svg) and [Super VL](report/super-120b.svg) heatmaps show input and cached tokens above output tokens and agent seconds. Each metric has one linear color scale across all 100 trials for that model. Values outside the quartiles by more than 1.5 times the interquartile range appear in amber. They stay in every calculation except color scaling. The separate `reports/` folder holds [exact values and normalized scores](reports/metrics.csv), [flagged values with trace paths](reports/outliers.csv) and [the eight scale ranges](reports/scales.csv). Use `--details PATH` to redirect those three files.

The `reported_*` columns sum available usage. An unmetered side request can make the complete total unknown. The all-attempt cost includes earlier attempts. Scores and comparisons use the latest recorded attempt. Each pair matches the same exact model ID, task, suite and repeat. Positive net wins mean more tasks solved. Percentage changes use the reference mean as the denominator.

The [discovery breakdown](report/discovery.csv) compares A with Base and A+B with B. Given original prompt size `p`, compact size `q` and turn counts `m` and `n`, the change in total input equals `m × (q − p)` plus `q × (n − m)` plus the change in tokens above each first prompt across all turns. These three quantities describe prompt size, turn count and later conversation growth. They are an accounting identity. A single trial cannot establish what caused a change in behavior.

### Original three-model experiment

The [paid model list](models.json) contains DeepSeek V4.1 Flash 1214, Qwen3.8 27B and Qwen3.5 9B. Each line starts one paid batch of 90 trials, 360 in total. Use separate terminals for concurrent execution, up to 16 simultaneous jobs with four workers per batch.

```sh
./benchmark run --batch baseline --agent base --workers 4
./benchmark run --batch discovery --agent discovery --workers 4
./benchmark run --batch compaction --agent compaction --workers 4
./benchmark run --batch combined --agent combined --workers 4
```

Rerunning a batch skips recorded trials. Add `--retry-errors` to retry infrastructure or API errors only. Each attempt keeps its own trace. A changed plan, agent, harness or task needs a fresh batch name. By default an unavailable model blocks launch before any completions. Add `--skip-unavailable` to leave unavailable jobs pending. To try the original one-tool control, use `./benchmark run --agent base --bash-only --batch original`.

### Compare results

Use `uv run --managed-python python -m bench.compare --results results/free` to rebuild the free dashboard after a run. The commands below target the original paid batches.

```sh
uv run --managed-python python -m bench.compare
uv run --managed-python python -m bench.compare --watch 30
./benchmark report --batch baseline
```

The first command reads all four batches and regenerates `results/comparison.html`, `results/comparison.md` and `results/comparison.csv`, including during a run. The HTML report has a model selector and shows stopping conditions, token usage, time, success, lookups, compactions and reported cost. The watch command refreshes the files every 30 seconds until all four batches have recorded all jobs. The last command refreshes one batch's CSV and summary. All three commands are local.

Use the paired rows to compare identical model/task/repeat selections. A win is a failure on the baseline and a pass on the variant. A loss is the reverse. Comparison means use scored attempts only. Per-batch token totals include errored attempts when known. The comparison's logged cost includes prior attempts and work in progress. A provider timeout can leave some spend unreported.

</details>

<details>
<summary><strong>Free benchmark</strong></summary>

Run **2 models × 4 agent variants × 10 tasks × 3 repeats = 240 trials**. Each model sees the same tasks and grading rules. The [free launcher](bench/free.py) uses these fixed OpenRouter IDs and requests `reasoning.enabled=false` on every turn.

| Model | Released | Total / active parameters |
| --- | --- | --- |
| [Nemotron 3 Nano Omni](https://openrouter.ai/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free) | April 2026 | 30B / 3B |
| [Nemotron 3.5 Super VL](https://openrouter.ai/nvidia/nemotron-3.5-super-vl:free) | October 2026 | 120B / 12B |

```sh
./benchmark free --plan
./benchmark free --wait-for-reset
```

The first command is local. The second runs or resumes all four variants under `results/free/`. It verifies zero pricing and tool support, caps prompt, completion and request prices at zero, and provides no alternate models. A billing error stops further requests. Each trial records the provider's actual reasoning count and cost when available.

Four workers interleave agents and models within each task and repeat. Requests start at least 3.2 seconds apart across all workers, including retries. The runner reads the [account's daily allowance](https://openrouter.ai/docs/api_reference/limits) before each session, counts every attempted request and reserves the final 40 for workers already running. A trial normally needs multiple requests. With `--wait-for-reset`, the process sleeps until 00:01 UTC at the daily limit and checks the account and models again. Omit that flag to exit at the limit. Persistent provider errors can pause one model. Rerunning skips scored jobs, retries errors in fresh sandboxes and preserves each attempt's trace.

Open [the live dashboard](results/free/comparison.html) while running. The summary [CSV](results/free/comparison.csv) and [Markdown](results/free/comparison.md) refresh alongside it. Each variant also writes `runs.csv` and `summary.json` when workers finish or pause. Dashboard seconds include throttling. Per-trial `pacing_s` counts local rate-limit and retry waits, `active_s` subtracts those waits from `agent_s`, and `request_attempts` includes retries. The same 900-second elapsed limit applies to all variants.

</details>

## Tool catalog

The baseline and compaction agent include the full Markdown guide on turn one, even for offline trials. The guide alone measures 3,888 tokens with cl100k_base. The actual request includes the function schemas, task prompt and other instructions. Check `first_input_tokens` for each model's count.

| Group | Functions |
| --- | --- |
| [Exa search](https://exa.ai/docs/get-started/exa-mcp) | One free, rate-limited keyless search returning up to three excerpts |
| [Public APIs](https://github.com/public-apis/public-apis) | 20 keyless HTTPS lookups covering packages, sample JSON, colors, emoji, geography, dates, currency, books, words and other reference data |
| Online task helpers | Five inspectors for the assigned CSV, Unicode, JSON Patch, npm and IANA sources |
| Offline task helpers | Five probes that run the agent's current implementation on small fixtures inside its sandbox |
| Bash | The original shell tool |

Online trials advertise 32 functions plus a documentation lookup when discovery is enabled. Task helpers need their corresponding workspace. Offline trials expose the five local probes, bash and the same optional documentation lookup. The dispatcher rejects network requests. Online inspectors retrieve missing source files through `fetch`. Each online task adds an extra cross-check in `tools.md`, such as testing JSON Patch against a sample post. These checks guide the agent, while the tests use pinned inputs. A public API outage or an optional lookup failure carries no automatic scoring penalty.

Edit the catalog to add a GET lookup. Each level-three heading names a function, its first sentence describes it, and its JSON block defines the fixed HTTPS URL template, optional dotted fields to extract, and a sample call. The keys and JSON types in `example` define the required parameters and supply the availability probe. The host escapes values and rejects redirects. Send only public inputs. Search and task-specific operations use the custom handlers in [bench](bench/).

`./benchmark tools` exercises the examples through the actual dispatcher with no model key. It reports failures individually and writes `results/tool-check.json`. The [saved live check](tool-availability.json) records an example snapshot. Refresh it with `./benchmark tools --out tool-availability.json`. Availability and rate limits can change.

## Agent variants

The model, suite, task and repeat identify a pair across batches. The order seed controls the job queue. Model sampling, provider routing, shared prompt caches and external response times can still vary.

| Agent | Tool instructions | Earlier exchanges | Tool execution |
| --- | --- | --- | --- |
| [Base](bench/base.py) | Entire catalog | Verbatim | Single attempt |
| [A · Discovery](bench/discovery.py) | Compact index | Verbatim | Single attempt |
| [B · Compaction](bench/compaction.py) | Entire catalog | Condensed | Single attempt |
| [A + B](bench/combined.py) | Compact index | Condensed | Single attempt |
| [C · Fixed rules](bench/policy.py) | Entire catalog | Verbatim | Deterministic classification |
| A + B + C | Compact index | Condensed | Deterministic classification |
| [D · Model classifier](bench/classifier.py) | Entire catalog | Verbatim | Classification with a side request |
| A + B + D | Compact index | Condensed | Classification with a side request |
| [E · Fold tool output](bench/fold.py) | Entire catalog | Verbatim | Select and verify excerpts |
| A + B + E | Compact index | Condensed | Select and verify excerpts |

<details>
<summary><strong>How variants A–E work</strong></summary>

### A · Discovery

The host parses the catalog to register the typed functions. The model receives their names, parameter schemas, one-sentence descriptions and inclusive line ranges. It can call a familiar function directly. Calling `get_tool_info` with `{"name":"npm_release"}` or with the advertised `first_line` and `last_line` returns the complete section from the heading through the closing JSON fence. Arbitrary ranges and disabled tools are rejected. The full guide stays out of the model's starting context in A and A + B.

### B · Compaction

The system message, task and schemas stay fixed. A step comprises one assistant message and **all** of its tool replies. After a step, the policy uses the last reported prompt size plus an estimate of the new exchange (3.5 serialized UTF-8 bytes per token). When no metering is available it estimates the entire request.

At **10,240 estimated input tokens**, keep the **three newest steps** exactly as they arrived. Reduce earlier steps to a single rolling note targeting at most **768 estimated tokens**. Skip compaction if fewer than 512 tokens would be saved. The threshold allows the initial catalog and a few small calls, while the three intact steps retain a typical edit, test and diagnosis. Large recent results can still exceed the threshold.

The note preserves short excerpts of assistant text, commands, results and errors. It retains the beginning and the end when records overflow. It can lose details in the middle. It never sends a separate summary request. Each rewrite appears as a `compaction` trace event with estimates, the note and turn counts. Use the actual provider counts to assess savings, since changing a prefix can reduce prompt-cache hits.

### C · Fixed tool policies

1. **Read-only.** Retry once on error. This covers search, public lookups, documentation and simple shell reads.
2. **Verifiable changes.** Run an independent read-only check after the initial operation, even when it reports an error. For source inspectors, compare file digests with the pinned manifest. For supported shell writes, verify exact contents, directory creation or removal. Retry a repeatable operation once only on a confirmed mismatch, then verify again. An inconclusive check never authorizes another write.
3. **Other changes.** Return control to the agent after one attempt. This includes arbitrary candidate programs, offline probes that run submitted code and commands with uncertain side effects.

All variants with C or D put one result per tool call in the main conversation. Successful output is preserved. Errors are condensed to a single line of at most 320 characters. The trace records intermediate attempts, check outcomes and timing. They stay out of subsequent prompts and compaction notes.

### D · Classification for each proposed call

The same model receives the current main request's messages and tool schemas with one appended classification task containing the proposed call. The branch disables tool use, sets temperature to zero and caps output at 192 tokens. It runs concurrently with the initial tool operation, including for bash commands. Calls that share a turn still execute in order. Each classifier sees the same pre-turn history.

The classifier chooses a type and can specify a structured check. The harness validates the check and controls replay. It never executes classifier-generated programs. Complex shell reads can be retried in a read-only sandbox. For a general write, a supplied check may observe the result, but only an independently recognized repeatable operation can be replayed. A missing, late or invalid classification falls back to type 3.

Agent time includes the wait for any outstanding classification. Token and cost totals include both main and classifier requests. The `classifier_*` columns show the classifier subset. `turns` counts only main model turns. `checks` and `retries` count harness actions. The dashboard compares each arm to its matched baseline.

### E · Fold each tool result before the next turn

[`run_fold_tool_call`](bench/fold.py) executes the operation once. Results up to 256 characters pass through verbatim. For longer text the harness removes obvious binary noise, takes up to 12,000 characters, numbers short pieces and opens a separate conversation with the same model. It includes the system instructions, task goal, just this tool's schema and description, the original call and the numbered result.

The first request selects relevant ranges. A second request reviews the selection against the result. Both have tool use disabled and share a 20-second budget, with at most 96 output tokens each. The main conversation receives one reply with exact excerpts and omission markers. The limit is 75% of the original character count or 2,400 characters, whichever is smaller. A malformed, oversized or late answer falls back to clipped text. Important context can be lost when selecting or clipping excerpts.

The trace records both side requests as `fold` events and the final reply as `fold_result`. Separate fields track short outputs, successful selections, fallbacks and character counts. The main totals include the side requests once. Character reduction alone does not measure total token savings.

</details>

## Tasks

| Offline | What the agent builds |
| --- | --- |
| [Downloads](tasks/offline/downloads/prompt.md) | Handle GET, HEAD, conditional requests and byte ranges in a WSGI service. |
| [Lending](tasks/offline/lending/prompt.md) | Migrate a SQLite lending database atomically and enforce checkout constraints. |
| [Profiles](tasks/offline/profiles/prompt.md) | Resolve inherited configuration templates, references, escaping and cycles. |
| [Rollout](tasks/offline/rollout/prompt.md) | Schedule a dependency graph across workers with exclusive locks. |
| [Telemetry](tasks/offline/telemetry/prompt.md) | Encode and incrementally decode framed binary data and recover from corruption. |

| Internet required | What the agent builds |
| --- | --- |
| [Airports](tasks/online/airports/prompt.md) | Join two Vega CSVs and rank routes by legs, bottleneck traffic and tie rules. |
| [Emoji](tasks/online/emoji/prompt.md) | Use Unicode 15.1 to tokenize multi-code-point emoji and summarize chat logs. |
| [JSON Patch](tasks/online/jsonpatch/prompt.md) | Implement six operations and report conformance against two upstream suites. |
| [Palette](tasks/online/palette/prompt.md) | Parse an npm color table and render accessible SVG swatches. |
| [Time zones](tasks/online/timezones/prompt.md) | Build a SQLite catalog of zones, coordinates, aliases and countries from IANA data. |

Each trial gets a fresh copy of the starter directory. Bash commands start there and share its files. The shell has no API key or direct network access. Online tasks use `fetch NAME` inside bash to request a live download from that task's [source manifest](tasks/online/airports/sources.json). The host checks the SHA-256 digest and keeps a copy for later requests in that trial. These tasks measure how well agents use specified public sources. The reference code stays outside the workspace. A separate offline process runs the hidden tests after the agent stops.

## Measurements

The baseline keeps temperature 0.1, 4,096 maximum completion tokens per request, 1,000 turns and a 120-second command timeout. The ten-variant experiment gives each agent 330 seconds. Older configurations default to 900 seconds. The harness also sets a 30-second grading limit and 32 KiB each for stdout and stderr per command. Linux containers have one CPU and 384 MiB each. macOS uses process CPU and file limits without a hard memory cap. Use a disposable machine for untrusted workloads.

Under `results/<batch>/` the harness writes the plan, per-trial JSONL traces and results, [CSV columns](bench/report.py) in `runs.csv`, and breakdowns by model and task in `summary.json`. Treat traces as private. Work directories are temporary.

- `passed` requires all hidden tests to pass, no skips and all required downloads. A final message alone earns no credit. Timeouts and turn limits still get graded. API and infrastructure errors have an empty score and are reported separately.
- `input_tokens` includes `cache_tokens`. The difference is also saved as `uncached_input_tokens`. `output_tokens` includes reported reasoning. Neither subset should be added a second time. Missing counts remain unknown in totals. Each assistant event records the returned model ID, provider and available usage, including cost in USD.
- `agent_s` measures elapsed time in the loop including API calls, retries, tools and downloads. `wall_s` includes setup, cleanup and grading. Summing parallel trial times gives total worker time. The report averages agent time over scored trials.
- `tool_calls` counts all requested calls, including bash. `commands` counts executed bash calls. `tool_errors` counts failed skill dispatches, including disabled functions. Traces record arguments, results and elapsed seconds for those tools. JSON summaries include invocation counts by name and mean first-request input tokens.

## Brief report

**Super VL 120B solved 32/100 trials. Lightning 30B solved 0/100.** Across both models, compaction (B) and discovery plus compaction (A+B) tied at 5/20, up from 2/20 for Base. A+B used 57% fewer input tokens and cost 38% less per trial than Base. Discovery alone (A) was fastest at 210 seconds on average.

In the 40-trial Lightning follow-up, all 20 online runs obtained their inputs. Individual test passes rose from 21% to 32% across Base and A+B, but no trial passed every check.

[Read the full report with plots, trace findings and the Lightning follow-up](REPORT.md).

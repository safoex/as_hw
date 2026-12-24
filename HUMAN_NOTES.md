# Two ideas for the next benchmark

These are proposals. The [paid run](REPORT.md) measured OpenRouter usage and task completion.

## 1. Control the cache on a self-hosted model

Keep the system prompt and tool schemas in a stable order before the variable task. [vLLM prefix caching](https://docs.vllm.ai/en/stable/features/automatic_prefix_caching/) can then reuse the model’s key/value (KV) state for the matching prefix.

When agents repeatedly load the same long skill or retrieved document **after different histories**, test caching that text as a separate block. [CacheBlend](https://arxiv.org/abs/2405.16444) selectively recomputes tokens to account for the new context. [LMCache documents how to enable it](https://docs.lmcache.ai/kv_cache_optimizations/cacheblend.html). [EPIC](https://proceedings.mlr.press/v267/hu25j.html) lets applications precompute immutable chunks and reference them by ID. For long tool histories, [AKV](https://arxiv.org/abs/2610.28577) lets the agent drop stale results and reposition retained keys.

Replay the same tasks with cold and warm caches. Compare time to first token, recomputed tokens, memory, end-to-end time and pass rate. Check quality when a document moves or its preceding text changes.

## 2. Let the harness handle predictable tool failures

Validate arguments and responses against JSON Schema or a typed equivalent. A valid call can still fail at execution. Give each known error a bounded recovery path.

- **Retry** a transient read failure once. Check API token expiry before dispatch and refresh once if needed through the host’s credential provider. Keep secrets out of prompts and traces.
- **Repair** one unambiguous problem locally. For example, map an approved temporary path into the workspace. Check resolved paths, CLI arguments and exit status. Preserve sandbox restrictions.
- **Verify** a write independently before replay. Retry only a repeatable operation with a confirmed missing effect. Escalate ambiguous outcomes to the agent.
- **Replan** once if local recovery fails. Share one deadline across attempts and stop repeated identical failures.

Keep intermediate checks in the trace. Return only the verified result or a short actionable error. Measure avoided model turns, context tokens and elapsed time to see when local recovery pays off.

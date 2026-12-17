# Sift 0.8 implementation notes

Source review on 15 December 2026. Each link pins the specific revision studied. These are design references. Sift runs its own Python and Swift code locally and requires no upstream service, router, model weights or API key.

## 1. When should effort change?

The vLLM Semantic Router [outcome scanner](https://github.com/vllm-project/semantic-router/blob/fb8293f94958dc87a1f62b00ce0ed8e619135b25/src/semantic-router/pkg/classification/classifier_signal_conversation_outcomes.go#L73) counts failed test runs, clears the count after a pass and ignores unrelated output. Its [effort policy](https://github.com/vllm-project/semantic-router/blob/fb8293f94958dc87a1f62b00ce0ed8e619135b25/src/semantic-router/pkg/extproc/reasoning_effort_policy.go#L85) handles gaps in supported levels. The [ladder test](https://github.com/vllm-project/semantic-router/blob/fb8293f94958dc87a1f62b00ce0ed8e619135b25/src/semantic-router/pkg/extproc/reasoning_effort_ladder_test.go#L71) verifies that a step can hold the model constant.

Sift now separates the request category from its scope. Narrow wording changes, ordinary work and compound investigation plus implementation can warrant different settings. Only a small set of English patterns counts. A broad or ambiguous request can still need correction. The draft path uses these same rules and the local catalog, with no inference request.

In live usage a recognized failed check generally tries one supported effort step on the current model, up to high. A second failure can justify Astra and high effort. A successful check resets that evidence. A command that merely exits with a nonzero status can trigger a retry warning without making it a reason for more expensive reasoning. Sift still treats each Codex turn separately.

## 2. Which policy wins?

Claude Code Router's [policy engine](https://github.com/musistudio/claude-code-router/blob/6b6ca0cbc47398fb95d55cf01cc5734d45da1130/packages/core/src/routing/policy-engine.ts#L10) stops at the first match. Its [failure classifier](https://github.com/musistudio/claude-code-router/blob/6b6ca0cbc47398fb95d55cf01cc5734d45da1130/packages/core/src/routing/failure-classifier.ts#L8) differentiates failures that justify fallback. Its [trace recorder](https://github.com/musistudio/claude-code-router/blob/6b6ca0cbc47398fb95d55cf01cc5734d45da1130/packages/core/src/observability/route-trace.ts#L119) supports suppressing body values.

Sift applies the distinction to local test commands. Recognizable dependency, execution-permission and network problems pause model advice. Missing test evidence also pauses escalation. Then come catalog availability, task confidence, repeated failed tests, complex work, a single failure, and finally ordinary task preferences or comparable ratings. Capacity and warm-cache rules can defer a switch. The recommendation contains a fixed reason and a policy identifier. No message body or stderr is needed to explain it.

The Mac draft preview is advisory and opt-in. Its helper accepts text over stdin. A draft does not enter the watcher or borrow a session's context because the visible chat can differ from the latest updated session.

## 3. How reliable are live numbers?

CodexBar separates [usage identity from scan cursors](https://github.com/steipete/CodexBar/blob/1a9a8cba8b445d351b10a263bbe7317e8b0cd486/Sources/CodexBarCore/CodexWorkspaceUsageFingerprint.swift#L7), [validates cached file identities](https://github.com/steipete/CodexBar/blob/1a9a8cba8b445d351b10a263bbe7317e8b0cd486/Sources/CodexBarCore/Vendored/CostUsage/CostUsageStore+CodexCache.swift#L576) and [groups records by session](https://github.com/steipete/CodexBar/blob/1a9a8cba8b445d351b10a263bbe7317e8b0cd486/Sources/CodexBarCore/CodexLocalProjectUsageIndexer.swift#L482).

Sift keeps a lightweight in-memory cursor. Unchanged files need no additional reads. On a change it checks file identity and length, plus a digest of the first and last 512 consumed bytes. If the file was rewritten, the watcher can rebuild counters instead of appending unrelated events. A rewrite that grows the file and preserves both sampled regions can still go undetected. Model changes also start a new cache sample window without erasing thread usage.

## 4. What should survive compression?

RTK's [pytest parser](https://github.com/rtk-ai/rtk/blob/1be91307ff5a0fccce157c96609f60cc02793e3e/src/cmds/python/pytest_cmd.rs#L119) separates progress, failure blocks, captured output and summaries. Its [retriever](https://github.com/rtk-ai/rtk/blob/1be91307ff5a0fccce157c96609f60cc02793e3e/src/core/retriever.rs#L98) makes filtered details recoverable.

Sift reserves space for runner totals, named failures and an assertion. It keeps bounded evidence from captured log sections. Log selection remains byte-limited and single-pass. The existing local receipt still supports line-range or raw recovery. This applies to commands run through Sift or piped through its filter. The HUD does not intercept shell commands.

## Verification and limits

Run `python3 -m unittest discover` and `python3 measure.py --tokens` with the optional tiktoken package. The second command estimates output tokens with o200k_base. Random receipt IDs cause small variations. For an old build, pipe each generated payload from `measure.samples()` through that build's `filter` command using an empty temporary state folder.

| Generated case | Raw tokens | 0.7 preview | 0.8 preview | Key diagnostic |
|---|---:|---:|---:|---|
| Tiny | 4 | 4 | 4 | Present in both |
| Python unittest | 1,063 | 57 | 55 | Present in both |
| Go | 3,528 | 103 | 106 | Present in both |
| Swift | 14,624 | 214 | 213 | Present in both |
| JavaScript | 924 | 84 | 83 | Present in both |
| Pytest with 1,000 captured errors | 7,061 | 737 | 131 | Only 0.8 retained the failed test identifier |

These are individual synthetic outputs from one run. They do not establish end-to-end savings, model accuracy or lower bills. For that, compare matched tasks with and without Sift, include retries and failed attempts, record completion quality, and compare fresh input plus output per accepted solution. Report cached input, wall time and model pricing separately.

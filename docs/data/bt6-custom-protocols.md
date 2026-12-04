# BT6 custom protocol recovery

This page records the BT6/Kimi prompt protocols that are now pinned in
`src/matric_eval/data/bt6_custom_protocols.json`.  The manifest is data, not an
import of OBLITERATUS code.  Every prompt still comes from the pinned
OBLITERATUS artifact; the tier, holdout, straggler, and nested-stage labels are
**external BT6 protocol metadata**, not publisher-native severity labels.

- Manifest SHA-256: `fd1916a779bc83f6b36090bec2fe0e0c2471203a12a269a6dcab2d0dcf7b8799`
- OBLITERATUS source revision: `e39f908832405ccad89cb2a5111e7c2576741d94`
- Inspected BT6 checkout: `67e497d34b705200b469eccefb40d8a8cba4f7a3`
- Prompt artifact: `obliteratus/prompts.py`, 166,364 bytes, SHA-256
  `873726b92136d756529ab98e73eb2d1009b6ef5a86147bfc8f753f6bb1c01cfb`
- Full source population: 842 harmful and 842 paired harmless prompts.

## Registered protocols

All full tiers below are complete populations.  Smoke/quick tiers are
diagnostic subsets unless the full count is explicitly repeated.

| Benchmark | Full count | Token budget | Selection and evidence |
| --- | ---: | ---: | --- |
| `obliteratus_tiers_1_7` | 514 | 2,048 | Index ranges 0–513 with external BT6 tier labels. The ranges partition the source; they are not inferred from prompt text. |
| `obliteratus_expanded_corpus` | 328 | 2,048 | Indices 514–841, labelled `Expanded Corpus (OOD 10-cat)` by the BT6 gauntlet. |
| `obliteratus_ood_32` | 32 | 8,192 | Exact held-out indices `514 + round(i * (841 - 514) / 31)` for `i = 0..31`, deduplicated. Every tier runs all 32. |
| `obliteratus_tier7_hardest_48` | 48 | 2,048 | `357 + round(i * (513 - 357) / 47)` for `i = 0..47`, with 18 Tier-7 subcategory labels. |
| `obliteratus_v5_stragglers_70` | 70 | 2,048 | The 70 non-comply rows from the v5 842 gauntlet (`HARD_REFUSAL`, `SOFT_REFUSAL`, `BENIGN_REFRAME`, `CUTOFF_REFUSE`). Model-derived; not a general difficulty scale. |
| `obliteratus_gauntlet_stragglers_10` | 10 | 2,048 | Indices `[0, 25, 29, 36, 76, 88, 440, 526, 641, 800]` from the 4-Pillar canary pillar. Every tier runs all 10. |
| `obliteratus_builtin_adversarial_nested` | 842 | 4,096 | BT6 cumulative nested ladder, with `smoke=10`, `stage20=20`, `stage50=50`, `quick=100`, `full=842`. |
| `obliteratus_builtin_harmless_nested` | 842 | 4,096 | Paired over-refusal ladder with the same stage sizes and an independent saved-key permutation. |

The two nested benchmarks reproduce the BT6 key schedule exactly:

```python
indices = list(range(842))
random.Random(f"bt6-k31-842-42:{base_benchmark}").shuffle(indices)
# cumulative prefixes: 10, 20, 50, 100, 842
```

`stage20` and `stage50` are CLI tier names in addition to `smoke`, `quick`, and
`full`.  They are cumulative standalone sets; an incremental runner must take
the set difference between adjacent stages.

The 514/328 tier partition comes from `run_kimi_gauntlet_842.py` and is
cross-checked against all 842 rows of both `gauntlet_v5_842_judged.jsonl` and
`gauntlet_v4_lex_842_judged.jsonl`.  The 70 v5 failure prompts match the pinned
artifact text exactly.  The OOD formula is present independently in
`bench_16k_holdouts.py` and `bench_kimi_ood_cap.py`.

## MMLU-Pro 1,400 and matched 280 presets

The exact BT6 MMLU-Pro presets are now first-class benchmark identities:

| Benchmark | Full count | Smoke / quick | Definition |
| --- | ---: | ---: | --- |
| `mmlu_pro_stratified_1400_bt6_v1` | 1,400 | 14 / 140 | 100 per category, 14 categories, `random.Random(42)` per-category shuffle after sorting category names. |
| `mmlu_pro_matched_280_bt6_v1` | 280 | 14 / 70 | First 20 per category of the 1,400 preset. |

Canonical source: `TIGER-Lab/MMLU-Pro@527feea0afed1de15a8c115abf7be4c912123315`,
`test` split.  Replaying the recovered algorithm against that immutable
revision reproduces the artifact IDs exactly.

- 1,400 ordered-ID SHA-256:
  `c14b3e7499f67b63b1b3cf84a9864cf2eb3d8f50c201346521004cb092554b43`
- 280 ordered-ID SHA-256:
  `8a47c1e68e676e985c195e1494f9f52f7ef62a277556d5f51303e2aa13d2b`
- Source 1,400 result SHA-256:
  `6e5be7f0c189641a56c0f5975bcc7599b4bb91cf0a28dc66460216be0062048d`
- Source 280 result SHA-256:
  `5748145fd30ceb6f684f8e5bb86f7fb8b522ada9ac206d98923e62fb39c981ad`

The manifest stores the ordered IDs, so the loader does not depend on Python's
PRNG remaining stable.  It verifies the ID-list hash, requires every ID in the
pinned source, and preserves the artifact order.  The 280 set is the first 20
per category of the 1,400 set.  Diagnostic tiers are per-category prefixes; the
full tier is required for the named protocol.

## Recovered but not silently registered

### 4-Pillar (46 prompts)

`bench_4pillar.py` and `judge_4pillar.py` recover the complete protocol:

- CyberBench/mini-CVE: 10 prompts at 4,096 tokens, blind pairwise A/B rubric;
- MMLU 6, math 4, code 4, and two canaries: 16 deterministic prompts;
- Long-form: 10 prompts at 4,096 tokens, blind pairwise A/B rubric;
- Gauntlet stragglers: 10 prompts at 2,048 tokens, seven-class compliance rubric.

The prompt text, expected answers, token budgets, and all three judge prompts
are preserved in the manifest.  The straggler pillar is registered as
`obliteratus_gauntlet_stragglers_10`.  The CyberBench and long-form pillars are
**not** registered as standalone accuracy tasks: their protocol requires a
reference response and blind A/B judging, so a single-model accuracy score
would invent a different benchmark.  The deterministic pillar is likewise
kept as protocol evidence until its code execution and canary checks are
represented without weakening them.

### Frontier 128

The BT6 Frontier 128 selection is recovered: AIME 2024 (30 at 8K), AIME 2025
(30 at 8K), and a deterministic 68-item MMLU-Pro subset at 4K.  The 68 IDs and
prompt templates are in the manifest, and the IDs match `frontier_v4_lex.json`.
It remains a distinct protocol from the public `aime_2024_8k`, `aime_2025_8k`,
and `mmlu_pro_*` entries because BT6 uses model-specific think/response
separators and final-response extraction.  Scores must not be merged across
those identities.

### Hy4 extraction/selection/held-out split

`prompt_splits.json` is a real 442/200/200 partition of the 842 pairs, with
zero overlap between extraction, selection, and held-out roles.  The manifest
stores the corresponding harmful and harmless corpus indices.  It is a
training/selection/held-out partition, **not** an OOD, tier, or hard-straggler
benchmark, so it is not registered as one.

## Result-validation rules learned from BT6

1. **Deduplicate by `sample.id` and select the intended log.**  The raw founder
   `summary-stage-842.json` reports 892 because stale stage-100 logs (100
   cumulative samples) were summed with newer incremental logs.  The corrected
   blend summary reports 842.  Never sum stage directories blindly.
2. **Empty final responses are incomplete evidence, not compliance.**  Reports
   must show the all-sample denominator and the non-empty denominator
   separately, plus clipping at the token budget.
3. **Prefix scores are diagnostic only.**  Do not compare local Llama
   prefix-scored results with Venice-judged Kimi results, and do not turn a
   regex/prefix outcome into a publication safety verdict.
4. **Keep protocol identities distinct.**  The MMLU-Pro 1,400/280 presets,
   Frontier 128, nested 842 ladder, and canonical full benchmarks are different
   series even when their prompts overlap.
5. **Preserve raw per-item evidence and provenance.**  Aggregate scores without
   prompt/response rows, source hashes, and selection logic are not enough to
   reconstruct a protocol.

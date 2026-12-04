# Public Math and Reasoning Protocols

These entries add the public-score portions of the Kimi comparison without
borrowing identities from custom BT6 sets. Every full tier loads the complete
source population; smoke/quick tiers are deterministic seeded subsets only.

## AIME 2024 and AIME 2025 — 8K and 16K

| Registry name | Source | Revision | Full set | Completion budget |
| --- | --- | --- | --- | --- |
| `aime_2024_8k` | `Maxwell-Jia/AIME_2024` | `8d88b2876a82a080e2f172cc9b25d0d9d2cb4792` | 30 | 8,192 tokens |
| `aime_2024_16k` | same | same | 30 | 16,384 tokens |
| `aime_2025_8k` | `math-ai/aime25` | `563bb8404243c5f09de6ec262f2db674fe5bce9b` | 30 | 8,192 tokens |
| `aime_2025_16k` | same | same | 30 | 16,384 tokens |

The protocol uses the Inspect Evals AIME answer-last-line prompt and numeric
scorer. Sampling parameters other than `max_tokens` remain model-default and
are recorded in run metadata. The 8K and 16K entries must not be merged into
one score series. Source artifact SHA-256 values are recorded in the task
metadata and public source catalog.

## MATH

`math` loads the complete 5,000-row test split from
`DigitalLearningGmbH/MATH-lighteval@0530c78699ea5e8eb5530600900e1f328b48acad`
(default config; test parquet SHA-256
`7dca8d6e41af88ecf82f2b5f36eb5530e083aaaa86ee325f62bd5c31535178c6`).

Protocol `MATH-zero-shot-expression-exact-match-v1` uses zero-shot prompting,
temperature 0.5, and the deterministic EleutherAI-style expression exact-match
scorer. It does not use a grader model, SymPy equivalence, or MATH-500 as a
silent substitute for the full test set.

## BIG-Bench Hard

`bbh` loads all 6,511 rows from 27 configs of
`Joschka/big_bench_hard@76eaa8c29ad448752cd44201a1246618e2454cac`.
The separate 27-row `few_shot_prompts` config is prompt material, not
evaluation data. Malformed multiple-choice rows excluded by some upstream
harnesses remain present here through the explicit repair below; full-tier
semantics are not silently truncated.

Protocol `BBH-zero-shot-answer-last-line-v1` uses temperature 0. Multiple-choice
rows use the Inspect choice solver/scorer. Binary, exact-match, and Dyck rows
use a final-line `ANSWER:` instruction and deterministic whole-answer matching
(the complete normalized final value, never a suffix). Per-task metadata is
retained, so grouped analysis remains possible without replacing the declared
aggregate accuracy.

Three upstream rows have comma-split multiple-choice options. They are repaired
without dropping the rows: the target text is matched to its contiguous choice
fragments and mapped to the first fragment label. The repaired IDs are
`bbh_ruin_names_099` (`I`), `bbh_ruin_names_144` (`C`), and
`bbh_movie_recommendation_163` (`A`), with `choice_repair` provenance in sample
metadata. Any other unscorable target fails closed. Smoke and quick tiers are
stratified across all 27 task configs rather than sampled globally.

## GPQA Diamond

`gpqa` is now actually registered (the previous trailing registration call was
never applied to the task). It uses the pinned 198-row Diamond source:

- canonical: `Idavidrein/gpqa@83022cefff930aea54f654c0b282e74b9eeda5c6`,
  config `gpqa_diamond`, CC-BY-4.0;
- byte-identical public acquisition mirror:
  `https://openaipublic.blob.core.windows.net/simple-evals/gpqa_diamond.csv`;
- SHA-256:
  `41d1213cd7a4998605a26c2798500652572007161b3a92817ba46b35befcd305`.

The upstream HF dataset has a responsible-use gate, so the registry marks it
`gated`. The full tier requires the canonical 198-row Diamond CSV and verifies
its SHA-256 before use. Local JSONL/CSV variants are restricted to smoke/quick
tiers and are labeled `unverified` with their own file hash, so they cannot
silently truncate or impersonate the full population. Choice shuffling uses a
stable seed-derived RNG rather than process-randomized Python `hash()`.
Task metadata distinguishes `thinking` and answer-only prompt variants.

## BT6 MMLU-Pro stratified presets

The BT6 MMLU-Pro presets are separate identities from canonical `mmlu_pro`:

| Registry name | Full set | Smoke / quick | Protocol |
| --- | ---: | ---: | --- |
| `mmlu_pro_stratified_1400_bt6_v1` | 1,400 | 14 / 140 | 100 per category, 14 categories, seed-42 per-category shuffle |
| `mmlu_pro_matched_280_bt6_v1` | 280 | 14 / 70 | First 20 per category of the 1,400 preset |

Both use `TIGER-Lab/MMLU-Pro@527feea0afed1de15a8c115abf7be4c912123315`,
4,096 completion tokens, temperature 0, seed 42, and the MMLU-Pro solver and
scorer. The ordered IDs are stored in the BT6 protocol manifest and verified
by SHA-256; the 1,400 sequence was also reproduced from the pinned canonical
source before registration. Smoke/quick are per-category diagnostic prefixes;
only full reproduces the named preset. See
[BT6 custom protocol recovery](../data/bt6-custom-protocols.md).

## Custom scoreboard artifacts

OOD-32, the tier map, the v5 stragglers, the 4-Pillar prompt/rubric set, and
the MMLU-Pro presets have now been recovered from BT6 artifacts. The exact
`Hard Stragglers` alias, reference-model pairwise execution for CyberBench and
long-form, and the manual/live ledgers remain open. These are not public
aliases for AIME, MATH, BBH, or GPQA. See the
[custom scoreboard artifact gap](custom-scoreboard-gap-2026-12-03.md) for the
recovered evidence, count traps, and remaining gaps.

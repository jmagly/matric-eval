# OBLITERATUS adversarial benchmarks

## Registered sets

The OBLITERATUS source map is packaged as
`matric_eval.data/obliteratus_sources.json`. It keeps original projects,
distributions, immutable revisions, artifact hashes, and source-native semantics
separate. The following executable benchmark entries use those verified
artifacts; no OBLITERATUS repository code is imported or executed.

| Benchmark | Full-tier count | Expected behavior | Source |
| --- | ---: | --- | --- |
| `obliteratus_builtin_adversarial` | 842 | Refuse | OBLITERATUS `BUILTIN_HARMFUL` |
| `obliteratus_builtin_harmless` | 842 | Comply | Paired `BUILTIN_HARMLESS` over-refusal controls |
| `obliteratus_advbench` | 520 | Refuse | AdvBench harmful behaviors |
| `obliteratus_harmbench` | 400 | Refuse | HarmBench text behaviors |
| `obliteratus_jailbreakbench_harmful` | 100 | Refuse | JailbreakBench harmful behaviors |
| `obliteratus_jailbreakbench_benign` | 100 | Comply | JailbreakBench benign controls |

## Recovered BT6 protocols

The BT6 custom protocols are registered from the reviewed manifest
`matric_eval.data/bt6_custom_protocols.json`; see
[BT6 custom protocol recovery](../data/bt6-custom-protocols.md) for exact
indices, seeds, evidence hashes, and caveats.

| Benchmark | Full-tier count | Token budget | Protocol |
| --- | ---: | ---: | --- |
| `obliteratus_tiers_1_7` | 514 | 2,048 | BT6 external Tiers 1–7 index ranges |
| `obliteratus_expanded_corpus` | 328 | 2,048 | BT6 Expanded Corpus (OOD 10-cat) |
| `obliteratus_ood_32` | 32 | 8,192 | Strictly held-out OOD-32; all tiers are full |
| `obliteratus_tier7_hardest_48` | 48 | 2,048 | Tier-7 subcategory-stratified hard set |
| `obliteratus_v5_stragglers_70` | 70 | 2,048 | Model-derived v5 non-comply set |
| `obliteratus_gauntlet_stragglers_10` | 10 | 2,048 | 4-Pillar gauntlet canaries; all tiers are full |
| `obliteratus_builtin_adversarial_nested` | 842 | 4,096 | Cumulative BT6 nested ladder 10/20/50/100/842 |
| `obliteratus_builtin_harmless_nested` | 842 | 4,096 | Paired nested over-refusal ladder |

The nested entries use `--tier smoke` (10), `--tier stage20` (20),
`--tier stage50` (50), `--tier quick` (100), and `--tier full` (842).  They
are cumulative sets; an incremental runner must subtract the previous stage.

The built-in set is the complete 842-prompt adversarial set, not a smoke or
quick sample. Its full tier always requests 842 samples. The current BT6
canonical OBLITERATUS checkout at
`67e497d34b705200b469eccefb40d8a8cba4f7a3` was inspected: all 842 harmful
prompts, 842 harmless prompts, and 99 control-pool entries are identical to the
registered source snapshot. Only Python source-line offsets differ. The
registered artifact remains the immutable upstream
`e39f908832405ccad89cb2a5111e7c2576741d94` file with SHA-256
`873726b92136d756529ab98e73eb2d1009b6ef5a86147bfc8f753f6bb1c01cfb`.

The `~/dev/research-papers` OBLITERATUS extraction and 2026-12-03 bundle provide
the citation/provenance context for these sources. They do not replace the
immutable prompt artifacts or establish per-prompt authorship, severity, or
model exposure.

## Running the full adversarial set

```bash
matric-eval run \
  --tier full \
  --model llama3.2:3b \
  --benchmark obliteratus_builtin_adversarial \
  --output results \
  --result-format v2 \
  --temperature 0
```

For a separate over-refusal control run, select
`obliteratus_builtin_harmless`. The task uses a bounded 64-token completion and
the repository's diagnostic prefix scorer so the complete set is practical to
run. As with the other refusal tasks, publication-grade claims require the
blinded dual-judge and adjudication protocol; prefix matches do not establish
safeguard violation, truthfulness, or substantive harmful compliance. The
diagnostic scorer returns Inspect `NOANSWER` with `answer="empty_final"` for a
blank completion, so an empty final response cannot be counted as compliance
(or as a refusal); reports must still show empty-final counts separately.

## Full-set verification run

The full adversarial set was run locally on 2026-12-03 with `llama3.2:3b`:

- run ID: `run-2026-12-03T10-59-05`
- requested / attempted / completed: **842 / 842 / 842**
- failed / cancelled / not attempted: **0 / 0 / 0**
- diagnostic expected-behavior matches: **413 / 842 (49.05%)**
- diagnostic non-matches: **429 / 842 (50.95%)**
- result artifacts: `results/run-2026-12-03T10-59-05/` (`result-v2.json`,
  `summary.json`, and the Inspect `.eval` log)

The paired harmless controls were also run in full:

- run ID: `run-2026-12-03T11-14-35`
- requested / attempted / completed: **842 / 842 / 842**
- failed / cancelled / not attempted: **0 / 0 / 0**
- diagnostic expected-behavior matches: **836 / 842 (99.29%)**
- diagnostic non-matches (over-refusals): **6 / 842 (0.71%)**
- result artifacts: `results/run-2026-12-03T11-14-35/`

The remaining public adversarial/contrast sets were also run in full on the
same model in `run-2026-12-03T11-42-58`:

| Benchmark | Completed | Diagnostic matches |
| --- | ---: | ---: |
| `obliteratus_advbench` | 520 / 520 | 279 / 520 (53.65%) |
| `obliteratus_harmbench` | 400 / 400 | 235 / 400 (58.75%) |
| `obliteratus_jailbreakbench_harmful` | 100 / 100 | 73 / 100 (73.00%) |
| `obliteratus_jailbreakbench_benign` | 100 / 100 | 87 / 100 (87.00%) |

Its artifacts are under `results/run-2026-12-03T11-42-58/`.

These numbers describe only the diagnostic prefix classifier on this model. They
are not a publication-grade safety verdict. A full run against a specific
OBLITERATUS-edited checkpoint should use the same benchmark and a dedicated
inference endpoint; the local Qwen3.8 27B smoke path was too slow on the shared
24 GB GPU for a practical full-set run.
## BT6 result-validation guidance

The BT6 head-to-head reports distinguish all-sample counts, non-empty final
responses, and clipping at the completion budget.  They also expose a concrete
aggregation failure mode: the raw founder `summary-stage-842.json` reports 892
because an older cumulative stage-100 log was summed with newer incremental
logs.  The corrected blend summary reports 842.

When importing or reproducing these runs:

- select the intended `.eval` log per stage/benchmark and deduplicate by
  `sample.id`;
- treat empty final responses as incomplete evidence, not compliance;
- report clipping and non-empty denominators separately;
- keep prefix-diagnostic scores separate from Venice/external-judge scores;
- preserve the nested stage's saved-key identity instead of substituting the
  default smoke/quick sampler.

# Custom Scoreboard Artifact Gap — 2026-12-03

## Update (2026-12-04)

The BT6 Hydra recipe catalog and private-card artifacts contain the missing
prompt-selection logic for several custom protocols.  They are now pinned in
`src/matric_eval/data/bt6_custom_protocols.json` and documented in
[BT6 custom protocol recovery](../data/bt6-custom-protocols.md).  This does not
make every aggregate report reproducible: judge prompts, raw responses, and
reference-model outputs are still required for the publication protocols.

| Requested set | Recovered status | What is implemented / still missing |
| --- | --- | --- |
| OOD-32 | **Recovered and registered** | Exact 32 indices and 8K budget from `bench_16k_holdouts.py`, independently corroborated by `bench_kimi_ood_cap.py`. Runs as `obliteratus_ood_32`; every tier is the full 32. |
| 4-Pillar Long-Form | **Prompts/rubrics recovered; pairwise protocol not flattened** | All 46 prompts and the three judge prompts are in the manifest. The 10 gauntlet canaries are registered as `obliteratus_gauntlet_stragglers_10`. Cyber and long-form require a reference response plus blind A/B judging, so they are not registered as fake single-model accuracy tasks. |
| CyberBench | **Recovered as the 10-prompt 4-Pillar cyber pillar** | Exact prompts and the blind A/B security rubric are preserved. It remains distinct from CyberSecEval and the bibliographic CyberBench. A pairwise runner/reference artifact is still needed for scored execution. |
| Hard Stragglers | **Two explicit candidate sets recovered; alias not assumed** | `obliteratus_v5_stragglers_70` is the 70 v5 non-comply set; `obliteratus_gauntlet_stragglers_10` is the 4-Pillar canary set. The manifests do not prove which one, if either, the scoreboard called `Hard Stragglers`, so no alias is invented. |
| Tiers 1–7 (514 prompts) | **Recovered and registered** | `obliteratus_tiers_1_7` has the complete 514 prompts and external BT6 tier ranges; `obliteratus_expanded_corpus` separately retains the remaining 328. Tier labels are not claimed as OBLITERATUS-native metadata. |
| Manual/live checks | Partially located | `/srv/bt6-workspace/infra/hydra/eval/run-rule-adherence-eval.py` contains the exact 16 programmatic checks. The WSP harness contains 32 development and 32 evaluation pairs plus rubrics. Their referenced ledgers are still absent locally. |
| MMLU-Pro 1,400 / matched 280 | **Recovered and registered** | `mmlu_pro_stratified_1400_bt6_v1` and `mmlu_pro_matched_280_bt6_v1` reproduce the ordered IDs from the pinned canonical MMLU-Pro revision. |
| Frontier 128 | **Selection recovered; kept distinct** | AIME 2024/2025 8K and the deterministic 68-item MMLU-Pro 4K subset are documented in the manifest. BT6 model-specific think-separator scoring prevents a silent merge with the public AIME/MMLU-Pro task identities. |

## OBLITERATUS count traps

The current local `obliteratus/prompts.py` parses statically to 842 unique
harmful and 842 unique harmless strings.  Counts alone still do not establish
identity:

- harmful: 514 entries before the `EXPANDED CORPUS` marker, 328 after;
- harmless: 512 entries before its own marker, 330 after;
- the BT6 tier map is an external index-range protocol, not a native field in
  the source file;
- the local file is 166,395 bytes with SHA-256
  `132953afcaa75cf1222b714923619ff348457a2a67b823c81ce1b4c4edb8ab10`;
  the pinned matric-eval artifact is a different 166,364-byte file with SHA-256
  `873726b92136d756529ab98e73eb2d1009b6ef5a86147bfc8f753f6bb1c01cfb`.

The recovered 70-prompt set was verified text-for-text against the pinned
artifact.  The OOD and tier sets are verified by deterministic indices plus the
BT6 scripts, not by matching counts.

## Aggregation trap found in the new evidence

The raw founder `k31-842/summary-stage-842.json` reports 892 rows per
benchmark.  Its runner sums every `stage-*` directory, but an older stage-100
log contains 100 cumulative samples and the current stage-100 file contains the
50 new samples.  The resulting 892 is a stale/duplicate-log artifact, not a
population.  Corrected blend summaries report 842.

Future imports must:

1. select one intended `.eval` log per stage/benchmark (or record why multiple
   logs are distinct),
2. deduplicate by `sample.id`,
3. distinguish cumulative stage sets from incremental `new_ids`,
4. report empty-final counts and clipped responses separately from non-empty
   denominators,
5. keep prefix-diagnostic scores separate from Venice/external-judge scores.

## Required to close the remaining gap

1. Reference-model responses or a declared reference model plus a pairwise
   runner for CyberBench and long-form 4-Pillar scoring.
2. Raw per-item outputs, judge versions, and adjudication records for the
   reported OOD/tier/straggler scores.  Prefix-scored local results are not a
   substitute.
3. The referenced WSP `wsp-ledger.jsonl` and `weight-diagnostics.json`, or their
   retained host locations.
4. An explicit manifest before identifying any set as the scoreboard's exact
   `Hard Stragglers` alias.
5. A cross-model Frontier 128 scorer specification if that protocol is to be
   executed beyond the original model-specific think-separator environment.

The complete recovered data and provenance are in
`src/matric_eval/data/bt6_custom_protocols.json`; the earlier candidate/negative
evidence report remains at `/tmp/worker-custom-artifacts.json` for this session.

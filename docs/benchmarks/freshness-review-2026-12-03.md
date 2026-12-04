# Dataset Freshness Review — 2026-12-03

This review rechecked the public benchmark pins, the public source catalog, and
the frozen study allocations against upstream metadata. Resolution of an
immutable pin is not evidence that the upstream tip is unchanged, so this review
also compared data-bearing file metadata and, where a pin moved, the actual rows,
answers, images, and evaluator compatibility.

The pin refresh produced 54 registry entries. Three new entries are intentionally
separate protocol identities: SWE-bench Pro V2, SWE-bench Pro V2 HARD, and
OSWorld 2.1. The subsequent OBLITERATUS integration adds six adversarial and
contrast benchmarks, bringing the registry to 60 entries. The public reasoning
integration then adds AIME 2024/2025 at independent 8K/16K budgets (four
entries), MATH, and BBH, and registers the existing GPQA implementation,
bringing the registry to 67 entries. No frozen study manifest was edited.

## Advanced pins

| Benchmark | Previous revision | Reviewed revision | Verified semantic delta |
| --- | --- | --- | --- |
| DS-1000 | `4416080ac5cb80bdf7576aefb8f9a0b4d5426a44` | `5971d92ccc491efd513c72e5f80e1e97a07a269b` | 1,000 rows and IDs retained. Prompts and reference code are unchanged. Six code contexts changed (rows 135 and 821–825); row 135 also changes `test_case_cnt` from 1 to 2. The local JSONL is now hash-bound. |
| MMMU | `98e6ac0cb9b7b2cd2c991b85a50762edc4aedc68` | `876ce5cb130f7f7e290ce4d9984357737d4db5cf` | Only the Finance validation shard and README changed. All 30 IDs, answers, and image bytes are unchanged; three question texts were corrected (`validation_Finance_5`, `_6`, `_9`). |
| MMMU-Pro | `563f3e84bb3b90893083a1f039cfa13077f2302b` | `0d7426df4ccb3d8704a992fe6850abee7c262127` | All three configs retain 1,730 ordered IDs and answers. One Finance prompt and one Chemistry option were corrected. Two vision images were re-rendered. Embedded `image_1`–`image_7` bytes in the standard shards are unchanged. |
| SWE-bench-Live MultiLang | `22091f6ce331c5c60c241d76512d4be7ee1a555b` | `b0c7fbf2a4b5c67823518c9a249cbdc4d61d67f2` | All 1,077 IDs across eight splits retained. C repairs 7 test patches, 8 log parsers, and 7 test-list records; C++ repairs one task's build/test metadata; TypeScript repairs 2 log parsers. Go, Java, JavaScript, Rust, and C# files are byte-identical. |
| SWE-bench Pro v1 | `7ab5114912baf22bb098818e604c02fe7ad2c11f` | `2d52cb3df914a3fcf80c7f66738b3a88ae37fc50`, config `v1` | The v1 parquet is byte-identical to the old default file (SHA-256 `c8cd7115496ad4e9a8b21d088cef576a65bf821bb542b24336f13f714cef13f8`), retaining 731 tasks and the v1 evaluator pipeline. |
| JudgmentBench | `945ff52f4c63c17006dc30ec35fefbddf3ccf58d` | `e4ae23e37c50065d4740b35bf7643616b709e436` | Every mapped CSV is byte-identical. README and upstream configuration metadata changed. New autograders, `followup/length_inversion`, and `supplemental/mixed_quality` are visible but excluded from the existing acquisition mapping. |

### DS-1000 local byte binding

The loader's canonical local file is
`/home/roctinam/data/evals/ds1000/ds1000.jsonl`. It was replaced with the exact
`test.jsonl` bytes from the reviewed upstream revision and is now checked before
loading:

- revision: `5971d92ccc491efd513c72e5f80e1e97a07a269b`
- SHA-256: `57b93fbde78ba5d0cc622648b1f0770a29c8cede9ad50d6cfc2d6598f8140702`
- size: 3,438,586 bytes

A full load returned 1,000 unique sample IDs. Representative changed rows 135,
821, and 825 converted successfully through `record_to_sample`, retaining their
reference targets and new code contexts. The DS-1000 scorer itself remains
intentionally unavailable until a dedicated dependency profile is qualified;
this review did not execute generated code.

### JudgmentBench mapped CSV hashes

All 16 mapped CSVs were downloaded at both revisions and their SHA-256 values
matched. The verified new-revision hashes are:

```text
autograders/gpt_5_4/annotations_comparative_judgment.csv  d16c022f58ea5670af889cfb9b78ff51ba3025c2a55f76617432f22da18d4049
autograders/gpt_5_4/annotations_rubric.csv  cfa0408c141ce0dae579967e238da2f1deb1dc8c7879e82e35dbbca86c7487cf
autograders/gpt_5_4/rubric_item_scores.csv  bfc193a59cf50292be9988dc75535c9fbbe2719b4598cb7326a73e234d82a36a
autograders/gpt_5_4_mini/annotations_comparative_judgment.csv  cbb11150b34f097f7087b9059ff3076fe32219e2493f613845fc69eaa1720153
autograders/gpt_5_4_mini/annotations_rubric.csv  7125c39104e6a24397d00be3bc0bff9dd1b2138ef9a8a457d6fb616e8a910954
autograders/gpt_5_4_mini/rubric_item_scores.csv  e0ec56a1eb6530062fc523023c3144c8db25ca06f9d9493beda7d4f6ce5550d6
base/documents.csv  e804a735cdfd34c535fd14451cd175dadd8bfd0453c584b1fddc05867b8c5214
base/rubric_items.csv  9afb9e3e82e536e30a9021aacd1ae0167ad2c6c5fd71693df11cf4da0a03ba18
base/tasks.csv  96d32a709796b476d8b493f6e2448bc22bce670a0949188e78aceb1f2e9a5903
human/annotations_comparative_judgment.csv  9dd45a24911e233299cb8de6984d565ff6f71ee6e08fa44fd370d4fb2b57e392
human/annotations_rubric.csv  b87224e83df69e75ea3e00952a4ed2d740dfec68cd61f02d26bcb60a30225e3c
human/annotator_experience_summary.csv  14ec5ceca9e77c52029afec22f07f4d1500895e446f62939f7d6b78bc6160dda
human/annotators.csv  fbcf80d9fbbb2cdcdee5714594c49c9f0137df89dfd9d71d1bfe7779c263c763
human/assignment_records.csv  3f0b0867b3d0c3c4692dccea5070d6aea67c271079a22f9f976c23d4a1851444
human/rubric_item_scores.csv  d6e68feecf13f10517d33adf08e176f3df5f083e8c0a507dfac007fa20cd1871
outputs/outputs.csv  05c6b5219e12790c453b77d95fa86ed01c713323721bab2ff147febc943d49e5
```

## Separate protocol identities

### SWE-bench Pro V2 and HARD-51

The new upstream default is V2 (642 tasks), with separate `hard` (51) and `v1`
(731) configs. The existing `swebench_pro` entry now reads config `v1` at the
new immutable revision without changing its bytes or its v1 evaluator pipeline.

V2 is not silently substituted for v1. Two new gated entries preserve the
release boundary:

- `swebench_pro_v2`: `ScaleAI/SWE-bench_Pro@2d52cb3df914a3fcf80c7f66738b3a88ae37fc50`,
  config `default`, 642 tasks, protocol `2.0.0-harbor`;
- `swebench_pro_v2_hard`: the same dataset revision, config `hard`, 51 tasks,
  protocol `2.0.0-hard-harbor`.

Both use the official Harbor release
`scaleapi/SWE-bench_Pro-os@66f92766bba642462d4bbe5479e83f91f9211862`
(the `v2.0.0` tag). They remain gated because V2 requires Harbor's offline,
locked agent phase and fresh-sandbox regrading; the v1 Inspect adapter and Docker
Hub images are not V2-compatible.

### OSWorld 2.1

OSWorld 2.1 is a matched bug-fix release, not a reason to move the existing
`osworld-v2-2026.08.08` entry to a moving task tip. The new `osworld2_1` entry
keeps the complete release bundle together:

| Component | Pin |
| --- | --- |
| Code tag | `xlang-ai/OSWorld-V2@3d778a3c9a34a079316f70df023b166700445792` (`osworld-v2.1`; release manifest base `325ab352e2ff7410854bf8e3324c391bc60e7526`) |
| Task files | `xlangai/osworld_v2_tasks@0a1aadad95aa79b00b3783e717d865089ab06e26` |
| Gated assets | `xlangai/osworld_v2_assets_gated@384b3834faba5700a7b589e6cc181490c9808949` |
| Public assets | `xlangai/osworld_v2_assets@3a140a3df8f351b22bb5b9526846f078e738777f` |
| Task hash manifest | `c54d428329be5ca72742a6becd49ee83cf739df5dea429bba182e1f3f21badfb` |
| VM archive SHA-256 | `14b08aa7ba6c023ecb91d46de8df5de32af4d1d6bd75ea925519caf9677fc8b3` |

The release manifest reports all 108 task files and 1,084 gated asset files
verified. The existing OSWorld 2.0 entry remains on its original task, asset,
and VM hashes.

## Public math and reasoning additions

The public reasoning entries are distinct protocols, not aliases for custom
BT6/Kimi scoreboard sets. Full-tier loads were byte/row-count verified:

| Entry | Immutable source | Full population |
| --- | --- | --- |
| `aime_2024_8k`, `aime_2024_16k` | `Maxwell-Jia/AIME_2024@8d88b2876a82a080e2f172cc9b25d0d9d2cb4792` | 30 unique problems each |
| `aime_2025_8k`, `aime_2025_16k` | `math-ai/aime25@563bb8404243c5f09de6ec262f2db674fe5bce9b` | 30 unique problems each |
| `math` | `DigitalLearningGmbH/MATH-lighteval@0530c78699ea5e8eb5530600900e1f328b48acad` | 5,000 unique test problems |
| `bbh` | `Joschka/big_bench_hard@76eaa8c29ad448752cd44201a1246618e2454cac` | 6,511 unique rows across all 27 configs |
| `gpqa` | `Idavidrein/gpqa@83022cefff930aea54f654c0b282e74b9eeda5c6` | 198 Diamond rows; local CSV SHA-256 `41d1213cd7a4998605a26c2798500652572007161b3a92817ba46b35befcd305` |

AIME token budgets are independent protocol identities. BBH retains all
6,511 rows, including three comma-split choice rows repaired with explicit
provenance rather than dropped. GPQA's mirror
bytes match the canonical HF git blob OID and are admitted through a local
hash-checked snapshot because the upstream dataset is access-gated. See
[Public Math and Reasoning Protocols](math-reasoning.md). The BT6 MMLU-Pro
1,400/280 presets are also implemented as separate identities from the retained
MMLU-Pro data pin. The BT6 OOD-32, tier, straggler, and nested-stage prompt
protocols have now been recovered and pinned; CyberBench/long-form pairwise
execution and the manual/live ledgers remain open. See the
[custom scoreboard artifact gap](custom-scoreboard-gap-2026-12-03.md) and
[BT6 custom protocol recovery](../data/bt6-custom-protocols.md).

## Retained pins and release decisions

| Source | Upstream observation | Disposition |
| --- | --- | --- |
| MMLU-Pro | Tip `b189ec765aa7ed75c8acfea42df31fdae71f97be` changes only README and `eval.yaml`; data files are unchanged. | Retained data pin `527feea0afed1de15a8c115abf7be4c912123315`. |
| Terminal-Bench 2.1 | GitHub provenance is `harbor-framework/terminal-bench-2-1`, not the Harbor registry ID `terminal-bench/terminal-bench-2-1`. Commit `5c8eadf1f393183288fa08b8f73ca9a469cc5e00` resolves in the GitHub repository; later commits change leaderboard automation only. | Corrected `dataset_source`, retained the data pin, and added local Git/`REVISION` verification before loading. The Harbor ID remains only the CLI dataset identifier. |
| Terminal-Bench 4.1.0 | `harbor-framework/terminal-bench@4070d6cef56a7d20cb5dc98d5e10ada88a6b9440` (`v4.1.0`) is a different task corpus/protocol. | Tracked separately; not substituted for Terminal-Bench 2.1. |
| tau2 1.0.1 | Upstream `v2.0.0` at `989d3285ae669e49503324bdb9981bf14fccedeb` adds multilingual/voice protocols and new domains. | Retained the existing 1.0.1 protocol; v2.0.0 is a separate upgrade, not a data refresh. |
| RULER | NeMo Skills tip `bcf059af55c20a89f797724598f9908d126153e6` changes the generator's sample count (500 to 100), data-format options, and output settings. | Retained the reviewed RULER v1 pin `f4a3fd8e524acd9abd1fea4387e8f179f6d51cf3`. |
| ARC-AGI-3 | Toolkit 0.9.10 at `f2e6fee26aba92243cf768a01c8e9f08b8579a31` changes API/validation code, not the registered environment IDs. | Retained toolkit 0.9.9 and its public environment manifest. |
| EvalPlus | Branch tip `26d6d00bb1fd0fa37f39c99d5290da67891d1c5e` has post-release code changes but no new dataset release. | Retained release pin `e5d0ed0bab96280b60b637ec7f15b5e4841b0cb2` (`v0.3.1`). |
| CyberSecEval 4 | PurpleLlama tip `87219c6200b25037d58251ebbc398f5c7ae2e074` changes benchmark and dataset implementation files. | Retained the CyberSecEval 4 protocol pin `fe05293b610dabc3967443f2dd4dc35c4e8971b6`. |
| OmniDocBench | Main tip `3b9b0bb6c778fff2a28c9123e2616443f1888296` changes README files and a model-inference helper only. | Retained versioned release `v1.7-2026-04-30`. |

All other public benchmark pins matched their upstream data tips, and the other
24 public catalog sources matched their recorded revisions. The frozen
study-distribution allocations remain unchanged. The study protocol validator
accepts the former Terminal-Bench Harbor ID only as a legacy alias for the
corrected canonical GitHub source, so frozen manifests stay byte-identical.

## Verification

- Offline registry audit: 67 benchmarks, 0 warnings, 0 errors.
- Live pinned-source audit: 67 benchmarks, 0 warnings, 0 errors, 48 info
  findings. GitHub API rate limiting falls back to GitHub web revision
  resolution; the report explicitly says `tip_freshness: not-checked`.
- `make ci` on the canonical titan checkout: 4,325 tests passed, 52 skipped;
  40 client-conformance tests passed; combined coverage 81.31% (floor 80%).
- `make ci` on Hydra `-21` with the staged public test data: 4,284 tests passed,
  93 skipped; 40 client-conformance tests passed; combined coverage 81.30%.
  The additional skips are the intentionally unstaged 8.4 GB LiveCodeBench
  corpus and environment-specific integration cases; no test failed.
- The live audit verifies that pins resolve. It does not claim that upstream
  tips are unchanged. No gated payload, gated agreement, live model evaluation,
  service action, commit, or push was performed.

For future evaluation design, the local research corpus references requested by
the handoff remain relevant: REF-1515 (harness disclosure), REF-1621 (MASEval
system-level evaluation), REF-2375 (LiveCodeBench Pro), REF-2389 (Terminal-Bench
3.0), REF-2814 (judge stability), and REF-3123 (rubric-judge failure modes).
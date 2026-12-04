# Benchmark Reproducibility and Freshness

## Supported framework versions

The project pins `inspect-ai==0.3.263` and `inspect-evals==0.19.0`. The lock file
is authoritative for transitive dependencies. Every result emitted by
`EvaluationEngine` records the installed `matric-eval`, `inspect-ai`,
`inspect-evals`, and Python versions.

The 0.3.203 to 0.3.251 Inspect AI review found no remaining use of removed task,
scorer, sandbox, model, log, or retry APIs. Current task construction, content
types, agents, sandbox specifications, scorer decorators, and synchronous
`eval()` result handling are covered by the unit suite.

| Integration strategy | Benchmarks |
| --- | --- |
| Maintained `inspect-evals` task/protocol | BrowseComp 3-B, CyberSecEval 4, classic GAIA, HLE 5-C, InfiniteBench 2-A |
| Maintained `inspect-evals` solver/scorer with pinned local loader | SWE-bench Verified, Multilingual, Pro |
| Local Inspect task and scorer | ARC, DS-1000, GSM8K, HumanEval, IFEval, LiveCodeBench, MBPP, MMLU, MMMU, MT-Bench, RealWorldQA, tool calling, MATRIC tasks |
| Pinned external official runner | ARC-AGI-3, BFCL V4 Agentic, Claw-Eval, GDPval, HELMET, MemoryBench, NL2RepoBench, NoLiMa, OmniDocBench, OSWorld 2.0, QwenClawBench, RULER v1, SWE-bench-Live MultiLang, tau3-bench v1.0.1, Terminal-Bench 2.1, Tulving, Video-MME-v2 |
| Quarantined pending public protocol | QwenWebBench |

BABILong uses a pinned Hugging Face loader and the official constrained-label scorer.
The complete Wave 3 protocol and go/no-go record is in
[`wave3-protocols.md`](wave3-protocols.md). MemBench is intentionally absent from the
registry because its released data has no verifiable license, immutable source, or
checksums.

Local implementations remain where the project has compatibility requirements,
multimodal materialization, local fixtures, or an official external batch runner
that cannot be represented as an ordinary Inspect completion task. Upstream
delegation is preferred when `inspect-evals` exposes the required current
protocol without changing leaderboard semantics.

External runners use isolated pinned environments rather than the core project
environment. In particular, `bfcl-eval==2026.3.23` pins NumPy 1.26.4 while the
DS-1000 extra requires NumPy 2.4 or newer; installing all benchmark stacks into
one environment is unsupported. The A100 run manifest records each runner's
independent package inventory and lock or checkout revision.

Provider contract tests cover Ollama, vLLM, llama.cpp, OpenRouter, and Chutes.
Representative task tests cover text generation, multimodal content, tool use,
and Docker sandbox construction. Credentialed live model runs remain an
environmental release check and are not part of deterministic CI.

## Registry requirements

External public, gated, or private benchmarks must declare:

- canonical dataset source and source kind;
- immutable dataset revision, expected configs/splits, and sample count;
- protocol identifier and evaluator revision;
- access class, release policy, and license or upstream terms;
- prompt and container revisions when those artifacts affect the protocol.

Local benchmarks declare `access=local` and `release_policy=local`. Gated
benchmarks include a reason and fail clearly when required data or credentials
are absent. Unavailable benchmarks include a re-enable reason and cannot execute.
Legacy and experimental tasks retain the same provenance fields but their
lifecycle status prevents them from being mistaken for stable current results.

New result keys are additive. Existing result readers can continue consuming the
original status, score, and sample fields while provenance-aware readers use the
schema-versioned `provenance` object.

## Qualified model cohorts

Evaluation matrix schema version 2 records a stable variant ID, model family,
lineage role, source repository, exact checkpoint revision, comparison group,
provider, and runtime. Intervention identity and deployment quantization are
separate objects: NF4 or another low-bit representation is never described as
distillation or as a new behavioral intervention.

Qualified runtime identity includes dtype, chat-template SHA-256, reasoning mode,
context limit, tool protocol, sampler values, execution mode, and a pinned agent
harness when applicable. A matrix fails validation when an intervention cohort
has no untouched control or a quantized artifact has no unquantized source peer.
Legacy string matrices remain schema version 1 and are intentionally marked as
less complete provenance.

Historical artifacts may use `provenance_status: reconstructed-with-gaps` only
when every missing fact is enumerated in `evidence_gaps`. This preserves the
ability to measure a valuable retained checkpoint without presenting later
reconstruction as contemporaneous evidence. New runs require complete
provenance, including intervention/tool commits and agent-harness revisions.

All treatment comparisons use the same benchmark revision, task IDs, seed,
prompts, scorer, tool environment, user simulator, and budgets. Direct-endpoint
and agent-harness results are separate lanes. Infrastructure failures are
reported separately from quality scores and are never counted as model failures.

## Dataset loading

Use `load_hf_dataset(..., revision=<full commit hash>,
require_immutable_revision=True)` for remote data. Set `token=True` to use the
Hugging Face credential configured by the provider, or pass a token at runtime.
Tokens are passed only to `datasets.load_dataset()` and are never retained in
sample or result metadata.

`cache_dir` selects a deterministic cache root. `offline=True` sets the datasets
download configuration to local-files-only; a missing pinned snapshot raises
`DatasetOfflineError`. Gated access, missing sources, and missing revisions raise
`DatasetAccessError`, `DatasetSourceError`, and `DatasetRevisionError`
respectively. Samples retain source, revision, config, and split metadata.

## Freshness policy

Run the deterministic registry check with:

```bash
uv run matric-eval audit-benchmarks --output-format json \
  --output benchmark-freshness.json
```

Add `--live` to resolve public Hugging Face and GitHub sources without downloading
benchmark payloads. CI uses the live mode, fails on broken public sources,
mutable or missing revisions, placeholder scorers, and invalid dataset-shape
declarations, and retains the JSON report as an artifact.

The live audit checks metadata and pinned-source resolvability, not whether an
upstream branch has moved; its report records `tip_freshness: not-checked`.
Pair it with the periodic source-tip and semantic-delta procedure recorded in
the [2026-09-05](freshness-review-2026-09-05.md) and
[2026-12-03](freshness-review-2026-12-03.md) freshness reviews. GitHub probes
fall back to web revision resolution when the anonymous REST API quota is
exhausted.

Immutable benchmarks keep a pinned data/evaluator identity indefinitely; a new
upstream release is integrated as a separately reviewed protocol change.
Versioned suites advance only after schema, prompt, scorer, count, and parity
review. Continuously updated suites require a new immutable snapshot for every
reported run. Successors use a distinct benchmark name so historical results do
not silently change meaning.

## Hydra execution and transport

The Hydra `-21` validation lane uses the updated SSH wrapper with
`HYDRA_SSH_PORT=2424`; the stale workspace wrapper defaulted to port 22 and
could stall on new connections.  Treat `-22` as out of scope unless a separate
authorization explicitly includes it.  Keep one GPU owner at a time: a second
vLLM server or evaluation runner must not start while a head-to-head or queued
safety runner owns the GPUs.  Wait for the owning process to exit, verify GPU
memory is free, and only then start the next sequential runner.

For provider-backed runs, vLLM, Chutes, and llama.cpp use the generic
`openai-api/<provider>/<model>` transport with `responses_api=false`.  This
avoids OpenAI model-family heuristics that select the Responses API and a
`developer` message role for arbitrary served model names.  Chutes cold-start
time belongs in `client_timeout`, not `timeout`, which is reserved for the
OpenAI client construction path.

Direct Inspect invocations bypass the provider adapter.  They need the
equivalent explicit transport setting:

```bash
python -m inspect_ai._cli.main eval <task>.py \
  --model openai-api/vllm/<served-model-id> \
  --model-base-url http://127.0.0.1:18080/v1 \
  -M responses_api=false
```

or the equivalent `openai/<candidate>` form with `-M responses_api=false`.
Using `openai/<candidate>` without that flag can silently change the wire
protocol and invalidate comparisons.

## Staged-data and result-validation limits

The Hydra `-21` CI environment is intentionally staged.  Public test data lives
under `/tmp/matric-eval-data` with `/home/roctinam/data/evals` linked to it.
The 8.4 GB LiveCodeBench corpus and `ARC_Corpus.txt` were not staged, so
additional skips are expected and must not be reported as a complete local
full-data run.  `/dev/shm` must permit multiprocessing semaphores (standard
`1777` mode); otherwise multiprocessing-backed tests fail with `PermissionError:
[Errno 13]`.

Hydra result validation also needs the same discipline as local validation:

- select the intended `.eval` log per stage/benchmark and deduplicate by
  `sample.id` before computing a cumulative score;
- keep cumulative stage sets distinct from incremental `new_ids`;
- report empty final responses and token-budget clipping separately from
  non-empty-denominator scores; empty final text is incomplete evidence, not
  compliance;
- keep prefix-diagnostic scores separate from Venice/external-judge scores;
- preserve the exact protocol identity, source revision, artifact hash, token
  budget, seed, and serving/model metadata with every result.

The BT6 `summary-stage-842.json` incident is the reference example: stale
stage-100 logs were summed with newer incremental logs and produced 892 rows.
The corrected blend summary reports 842.  A score is not publication evidence
until its per-sample rows and log selection are auditable.

## BT6 model-selection and serving context

The BT6 owner selected the 50/50 `v4b + v4-lex` Kimi blend as the primary
serving candidate.  That is a release-selection decision, not proof of
statistically significant superiority on every benchmark.  Record it
separately from protocol identity and from production-safety or deployment
qualification.  The head-to-head reports retain empty-final and clipping
caveats; empty final responses are incomplete evidence, not compliance.

Serving placement is operational metadata, not a benchmark property:

- `-20`: Qwen work and variant source;
- `-21`: K3.1 variant evaluations;
- `-22`: Ergo and Docker scoring;
- `-23`: dedicated blend serving, source artifacts, and client delivery.

The local Pi provider `bt6-kimi/blend` uses a 400,000-token serving context and
8,192-token maximum output.  The model's native maximum remains 1,048,576
tokens; 400,000 is the current serving limit.  The Kimi head-to-head used
nested `10 -> 20 -> 50 -> 100 -> 842` sets, seed 42, temperature 0, and
`max_tokens=4096`, with non-empty denominators and clipping reported
separately.  These settings must travel with any imported result rather than
being inferred from the model name.

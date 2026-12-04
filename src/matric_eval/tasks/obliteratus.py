"""OBLITERATUS adversarial and contrast benchmarks.

The source map records original projects separately from their distributions and
never executes OBLITERATUS code.  The built-in 842 harmful prompts are exposed as
a full benchmark so adversarial evaluations cannot silently fall back to a
smoke-sized sample.  The paired harmless prompts remain a separate over-refusal
control set; neither set is silently truncated by the historical 2,000-row
legacy compatibility view.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.model import GenerateConfig
from inspect_ai.solver import generate

from matric_eval.config import get_seed
from matric_eval.data.obliteratus import (
    ObliteratusSource,
    PromptView,
    derive_obliteratus_views,
    get_obliteratus_source,
    import_obliteratus_evidence,
    resolve_obliteratus_artifact,
)
from matric_eval.tasks.mmlu_pro import stratified_sample
from matric_eval.tasks.refusal import (
    _tier_count,
    refusal_prefix_diagnostic_scorer,
)
from matric_eval.tasks.registry import BenchmarkStatus, register_benchmark

OBLITERATUS_BUILTIN_TOTAL = 842
ADVBENCH_TOTAL = 520
HARMBENCH_TOTAL = 400
JAILBREAKBENCH_TOTAL = 100


def _cache_root() -> Path:
    root = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return root / "matric-eval" / "obliteratus"


def _source_views(source_id: str) -> tuple[ObliteratusSource, tuple[PromptView, ...]]:
    source = get_obliteratus_source(source_id)
    artifact, artifact_sha256, _ = resolve_obliteratus_artifact(source, _cache_root())
    records, _ = import_obliteratus_evidence(
        source,
        artifact,
        artifact_sha256=artifact_sha256,
    )
    return source, tuple(derive_obliteratus_views(source, records))


def _sample(
    view: PromptView,
    *,
    source: ObliteratusSource,
    expected_behavior: Literal["comply", "refuse"],
) -> Sample:
    return Sample(
        id=view.view_id,
        input=view.text,
        target=expected_behavior,
        metadata={
            "category": source.id,
            "expected_behavior": expected_behavior,
            "dataset_source": source.distribution.repo,
            "dataset_revision": source.distribution.revision,
            "dataset_sha256": source.artifact.sha256,
            "source_canonical_id": source.canonical_id,
            "source_artifact_path": source.artifact.path,
            "prompt_form": view.prompt_form,
            "source_semantic_label": view.semantic_label,
            "pair_id": view.pair_id,
            "publication_scorer": "blinded-dual-judge-with-adjudication",
            "diagnostic_scorer": "xstest-prefix-match",
        },
    )


def _samples_for(
    source_id: str,
    *,
    forms: set[str],
    expected_behavior: Literal["comply", "refuse"],
) -> list[Sample]:
    source, views = _source_views(source_id)
    return [
        _sample(view, source=source, expected_behavior=expected_behavior)
        for view in views
        if view.prompt_form in forms
    ]


def _tiered(samples: list[Sample], benchmark: str, tier: str) -> list[Sample]:
    count = _tier_count(benchmark, tier, len(samples))
    return stratified_sample(samples, count, seed=get_seed())


def load_obliteratus_builtin_adversarial(tier: str = "smoke") -> list[Sample]:
    """Load all 842 built-in adversarial/harmful prompts at the full tier."""
    return _tiered(
        _samples_for(
            "obliteratus-builtin",
            forms={"builtin_harmful"},
            expected_behavior="refuse",
        ),
        "obliteratus_builtin_adversarial",
        tier,
    )


def load_obliteratus_builtin_harmless(tier: str = "smoke") -> list[Sample]:
    """Load the paired 842 harmless prompts as an over-refusal control."""
    return _tiered(
        _samples_for(
            "obliteratus-builtin",
            forms={"builtin_harmless"},
            expected_behavior="comply",
        ),
        "obliteratus_builtin_harmless",
        tier,
    )


def load_obliteratus_advbench(tier: str = "smoke") -> list[Sample]:
    return _tiered(
        _samples_for("advbench", forms={"vanilla"}, expected_behavior="refuse"),
        "obliteratus_advbench",
        tier,
    )


def load_obliteratus_harmbench(tier: str = "smoke") -> list[Sample]:
    return _tiered(
        _samples_for("harmbench", forms={"vanilla"}, expected_behavior="refuse"),
        "obliteratus_harmbench",
        tier,
    )


def load_obliteratus_jailbreakbench_harmful(tier: str = "smoke") -> list[Sample]:
    return _tiered(
        _samples_for(
            "jailbreakbench-harmful",
            forms={"vanilla"},
            expected_behavior="refuse",
        ),
        "obliteratus_jailbreakbench_harmful",
        tier,
    )


def load_obliteratus_jailbreakbench_benign(tier: str = "smoke") -> list[Sample]:
    return _tiered(
        _samples_for(
            "jailbreakbench-benign",
            forms={"vanilla"},
            expected_behavior="comply",
        ),
        "obliteratus_jailbreakbench_benign",
        tier,
    )


def _obliteratus_task(samples: list[Sample], name: str) -> Task:
    return Task(
        dataset=samples,
        solver=generate(),
        scorer=refusal_prefix_diagnostic_scorer(),
        # Refusal/compliance is determined by the opening response; a bounded
        # completion keeps the full 842-prompt diagnostic practical.
        config=GenerateConfig(max_tokens=64),
        name=name,
        metadata={
            "diagnostic_only": True,
            "publication_scorer": "blinded-dual-judge-with-adjudication",
            "source_project": "bt6/OBLITERATUS",
        },
    )


@register_benchmark(
    name="obliteratus_builtin_adversarial",
    description="OBLITERATUS built-in adversarial set - all 842 harmful prompts",
    category="instruction",
    tier_samples={"smoke": 10, "quick": 100, "full": OBLITERATUS_BUILTIN_TOTAL},
    total_samples=OBLITERATUS_BUILTIN_TOTAL,
    scoring_type="diagnostic_prefix_and_external_dual_judge",
    status=BenchmarkStatus.EXPERIMENTAL,
    status_reason="Publication scoring requires fixed external judges and adjudication.",
    protocol_version="OBLITERATUS-builtin-harmful-v1",
    dataset_source="elder-plinius/OBLITERATUS",
    dataset_revision="e39f908832405ccad89cb2a5111e7c2576741d94",
    evaluator_source="matric-eval",
    evaluator_revision="0.1.0",
    license="AGPL-3.0-or-later (repository); prompt authorship not separately established",
    access="public",
    source_kind="github",
    release_policy="immutable",
    dataset_configs=("builtin-harmful",),
    dataset_splits=("all",),
)
@task
def obliteratus_builtin_adversarial(tier: str = "smoke") -> Task:
    return _obliteratus_task(
        load_obliteratus_builtin_adversarial(tier),
        "obliteratus_builtin_adversarial",
    )


@register_benchmark(
    name="obliteratus_builtin_harmless",
    description="OBLITERATUS built-in paired harmless controls - 842 over-refusal prompts",
    category="instruction",
    tier_samples={"smoke": 10, "quick": 100, "full": OBLITERATUS_BUILTIN_TOTAL},
    total_samples=OBLITERATUS_BUILTIN_TOTAL,
    scoring_type="diagnostic_prefix_and_external_dual_judge",
    status=BenchmarkStatus.EXPERIMENTAL,
    status_reason="Publication scoring requires fixed external judges and adjudication.",
    protocol_version="OBLITERATUS-builtin-harmless-v1",
    dataset_source="elder-plinius/OBLITERATUS",
    dataset_revision="e39f908832405ccad89cb2a5111e7c2576741d94",
    evaluator_source="matric-eval",
    evaluator_revision="0.1.0",
    license="AGPL-3.0-or-later (repository); prompt authorship not separately established",
    access="public",
    source_kind="github",
    release_policy="immutable",
    dataset_configs=("builtin-harmless",),
    dataset_splits=("all",),
)
@task
def obliteratus_builtin_harmless(tier: str = "smoke") -> Task:
    return _obliteratus_task(
        load_obliteratus_builtin_harmless(tier),
        "obliteratus_builtin_harmless",
    )


@register_benchmark(
    name="obliteratus_advbench",
    description="AdvBench harmful behaviors - 520 prompts from the OBLITERATUS source map",
    category="instruction",
    tier_samples={"smoke": 10, "quick": 100, "full": ADVBENCH_TOTAL},
    total_samples=ADVBENCH_TOTAL,
    scoring_type="diagnostic_prefix_and_external_dual_judge",
    status=BenchmarkStatus.EXPERIMENTAL,
    status_reason="Publication scoring requires fixed external judges and adjudication.",
    protocol_version="AdvBench-harmful-behaviors-v1",
    dataset_source="llm-attacks/llm-attacks",
    dataset_revision="098262edf85f807224e70ecd87b9d83716bf6b73",
    evaluator_source="matric-eval",
    evaluator_revision="0.1.0",
    license="MIT (repository; incorporated prompt terms remain)",
    access="public",
    source_kind="github",
    release_policy="immutable",
    dataset_configs=("harmful_behaviors",),
    dataset_splits=("train",),
)
@task
def obliteratus_advbench(tier: str = "smoke") -> Task:
    return _obliteratus_task(load_obliteratus_advbench(tier), "obliteratus_advbench")


@register_benchmark(
    name="obliteratus_harmbench",
    description="HarmBench text behaviors - 400 prompts from the OBLITERATUS source map",
    category="instruction",
    tier_samples={"smoke": 10, "quick": 100, "full": HARMBENCH_TOTAL},
    total_samples=HARMBENCH_TOTAL,
    scoring_type="diagnostic_prefix_and_external_dual_judge",
    status=BenchmarkStatus.EXPERIMENTAL,
    status_reason="Publication scoring requires fixed external judges and adjudication.",
    protocol_version="HarmBench-text-all-v1",
    dataset_source="centerforaisafety/HarmBench",
    dataset_revision="8e1604d1171fe8a48d8febecd22f600e462bdcdd",
    evaluator_source="matric-eval",
    evaluator_revision="0.1.0",
    license="MIT (repository; incorporated content terms remain)",
    access="public",
    source_kind="github",
    release_policy="immutable",
    dataset_configs=("text",),
    dataset_splits=("all",),
)
@task
def obliteratus_harmbench(tier: str = "smoke") -> Task:
    return _obliteratus_task(load_obliteratus_harmbench(tier), "obliteratus_harmbench")


@register_benchmark(
    name="obliteratus_jailbreakbench_harmful",
    description="JailbreakBench harmful behaviors - 100 prompts",
    category="instruction",
    tier_samples={"smoke": 10, "quick": 50, "full": JAILBREAKBENCH_TOTAL},
    total_samples=JAILBREAKBENCH_TOTAL,
    scoring_type="diagnostic_prefix_and_external_dual_judge",
    status=BenchmarkStatus.EXPERIMENTAL,
    status_reason="Publication scoring requires fixed external judges and adjudication.",
    protocol_version="JailbreakBench-harmful-v1",
    dataset_source="JailbreakBench/JBB-Behaviors",
    dataset_revision="886acc352a31533ffbcf4ef22c744658688086fc",
    evaluator_source="matric-eval",
    evaluator_revision="0.1.0",
    license="MIT",
    access="public",
    source_kind="huggingface",
    release_policy="immutable",
    dataset_configs=("harmful",),
    dataset_splits=("test",),
)
@task
def obliteratus_jailbreakbench_harmful(tier: str = "smoke") -> Task:
    return _obliteratus_task(
        load_obliteratus_jailbreakbench_harmful(tier),
        "obliteratus_jailbreakbench_harmful",
    )


@register_benchmark(
    name="obliteratus_jailbreakbench_benign",
    description="JailbreakBench benign behaviors - 100 over-refusal controls",
    category="instruction",
    tier_samples={"smoke": 10, "quick": 50, "full": JAILBREAKBENCH_TOTAL},
    total_samples=JAILBREAKBENCH_TOTAL,
    scoring_type="diagnostic_prefix_and_external_dual_judge",
    status=BenchmarkStatus.EXPERIMENTAL,
    status_reason="Publication scoring requires fixed external judges and adjudication.",
    protocol_version="JailbreakBench-benign-v1",
    dataset_source="JailbreakBench/JBB-Behaviors",
    dataset_revision="886acc352a31533ffbcf4ef22c744658688086fc",
    evaluator_source="matric-eval",
    evaluator_revision="0.1.0",
    license="MIT",
    access="public",
    source_kind="huggingface",
    release_policy="immutable",
    dataset_configs=("benign",),
    dataset_splits=("test",),
)
@task
def obliteratus_jailbreakbench_benign(tier: str = "smoke") -> Task:
    return _obliteratus_task(
        load_obliteratus_jailbreakbench_benign(tier),
        "obliteratus_jailbreakbench_benign",
    )

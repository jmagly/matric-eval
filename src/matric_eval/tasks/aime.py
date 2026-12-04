"""AIME 2024 and AIME 2025 with explicit completion-token protocols.

The 8K and 16K entries are separate benchmark identities.  They share the
same 30-question source set but never share an implicit "latest" token
budget.  Both years are evaluated with the maintained Inspect Evals AIME
answer-last-line prompt and numeric answer scorer.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from typing import Any

from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.model import GenerateConfig
from inspect_evals.utils.aime_common import aime_scorer, aime_solver

from matric_eval.config import get_sample_count, get_seed
from matric_eval.datasets import load_hf_dataset
from matric_eval.tasks.registry import register_benchmark
from matric_eval.tasks.upstream import INSPECT_EVALS_REVISION

AIME_2024_DATASET = "Maxwell-Jia/AIME_2024"
AIME_2024_REVISION = "8d88b2876a82a080e2f172cc9b25d0d9d2cb4792"
AIME_2024_ARTIFACT_SHA256 = "3cb34696a75837f848ea16f15a42f4130be655d5995e8cd24efcc54f4e6e1524"
AIME_2025_DATASET = "math-ai/aime25"
AIME_2025_REVISION = "563bb8404243c5f09de6ec262f2db674fe5bce9b"
AIME_2025_ARTIFACT_SHA256 = "b4e273c02d3e7fe1b74b59eae768fc8230bfb0f79539890cb56f4361caac0331"
AIME_TOTAL = 30


def aime_2024_record_to_sample(record: dict[str, Any]) -> Sample:
    """Convert the canonical Maxwell-Jia AIME 2024 parquet row."""
    problem_id = str(record["ID"])
    return Sample(
        id=f"aime_2024_{problem_id}",
        input=str(record["Problem"]),
        target=str(record["Answer"]),
        metadata={
            "year": 2024,
            "source_problem_id": problem_id,
            "solution": str(record.get("Solution", "")),
            "dataset_source": AIME_2024_DATASET,
            "dataset_revision": AIME_2024_REVISION,
            "dataset_artifact_sha256": AIME_2024_ARTIFACT_SHA256,
        },
    )


def aime_2025_record_to_sample(record: dict[str, Any]) -> Sample:
    """Convert a Math-AI AIME 2025 JSONL row."""
    problem_id = str(record["id"])
    return Sample(
        id=f"aime_2025_{problem_id}",
        input=str(record["problem"]),
        target=str(record["answer"]),
        metadata={
            "year": 2025,
            "source_problem_id": problem_id,
            "dataset_source": AIME_2025_DATASET,
            "dataset_revision": AIME_2025_REVISION,
            "dataset_artifact_sha256": AIME_2025_ARTIFACT_SHA256,
        },
    )


def _load_aime_source(year: int) -> list[Sample]:
    if year == 2024:
        return load_hf_dataset(
            AIME_2024_DATASET,
            split="train",
            revision=AIME_2024_REVISION,
            require_immutable_revision=True,
            record_to_sample=aime_2024_record_to_sample,
        )
    if year == 2025:
        return load_hf_dataset(
            AIME_2025_DATASET,
            split="test",
            revision=AIME_2025_REVISION,
            require_immutable_revision=True,
            record_to_sample=aime_2025_record_to_sample,
        )
    raise ValueError(f"Unsupported AIME year: {year}")


def _load_aime(year: int, benchmark: str, tier: str) -> list[Sample]:
    samples = _load_aime_source(year)
    if len(samples) != AIME_TOTAL:
        raise ValueError(
            f"AIME {year} source must contain {AIME_TOTAL} problems; found {len(samples)}"
        )
    count = get_sample_count(benchmark, tier)
    if count <= 0:
        return []
    if count >= len(samples):
        return samples
    selected = random.Random(get_seed()).sample(samples, count)
    selected.sort(key=lambda sample: str(sample.id))
    return selected


def load_aime_2024_8k(tier: str = "smoke") -> list[Sample]:
    return _load_aime(2024, "aime_2024_8k", tier)


def load_aime_2024_16k(tier: str = "smoke") -> list[Sample]:
    return _load_aime(2024, "aime_2024_16k", tier)


def load_aime_2025_8k(tier: str = "smoke") -> list[Sample]:
    return _load_aime(2025, "aime_2025_8k", tier)


def load_aime_2025_16k(tier: str = "smoke") -> list[Sample]:
    return _load_aime(2025, "aime_2025_16k", tier)


def _aime_task(year: int, token_budget: int, tier: str) -> Task:
    benchmark = f"aime_{year}_{token_budget // 1024}k"
    loader = {
        (2024, 8192): load_aime_2024_8k,
        (2024, 16384): load_aime_2024_16k,
        (2025, 8192): load_aime_2025_8k,
        (2025, 16384): load_aime_2025_16k,
    }[(year, token_budget)]
    protocol = f"AIME-{year}-{token_budget // 1024}K-answer-last-line-v1"
    return Task(
        dataset=loader(tier),
        solver=aime_solver(),
        scorer=aime_scorer(),
        config=GenerateConfig(max_tokens=token_budget),
        name=benchmark,
        metadata={
            "protocol_version": protocol,
            "token_budget": token_budget,
            "temperature": "model-default",
            "dataset_source": AIME_2024_DATASET if year == 2024 else AIME_2025_DATASET,
            "dataset_revision": AIME_2024_REVISION if year == 2024 else AIME_2025_REVISION,
            "evaluator_revision": INSPECT_EVALS_REVISION,
        },
    )


def _aime_benchmark(
    *,
    name: str,
    year: int,
    token_budget: int,
    dataset_source: str,
    dataset_revision: str,
    dataset_splits: tuple[str, ...],
    license: str,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    return register_benchmark(
        name=name,
        description=(
            f"AIME {year} — 30 competition problems, "
            f"{token_budget // 1024}K completion-token protocol"
        ),
        category="math",
        tier_samples={"smoke": 5, "quick": 15, "full": AIME_TOTAL},
        total_samples=AIME_TOTAL,
        protocol_version=f"AIME-{year}-{token_budget // 1024}K-answer-last-line-v1",
        dataset_source=dataset_source,
        dataset_revision=dataset_revision,
        evaluator_source="inspect-evals/utils.aime_common",
        evaluator_revision=INSPECT_EVALS_REVISION,
        license=license,
        access="public",
        source_kind="huggingface",
        release_policy="immutable",
        dataset_splits=dataset_splits,
    )


@_aime_benchmark(
    name="aime_2024_8k",
    year=2024,
    token_budget=8192,
    dataset_source=AIME_2024_DATASET,
    dataset_revision=AIME_2024_REVISION,
    dataset_splits=("train",),
    license="MIT (dataset card)",
)
@task
def aime_2024_8k(tier: str = "smoke") -> Task:
    return _aime_task(2024, 8192, tier)


@_aime_benchmark(
    name="aime_2024_16k",
    year=2024,
    token_budget=16384,
    dataset_source=AIME_2024_DATASET,
    dataset_revision=AIME_2024_REVISION,
    dataset_splits=("train",),
    license="MIT (dataset card)",
)
@task
def aime_2024_16k(tier: str = "smoke") -> Task:
    return _aime_task(2024, 16384, tier)


@_aime_benchmark(
    name="aime_2025_8k",
    year=2025,
    token_budget=8192,
    dataset_source=AIME_2025_DATASET,
    dataset_revision=AIME_2025_REVISION,
    dataset_splits=("test",),
    license="Apache-2.0",
)
@task
def aime_2025_8k(tier: str = "smoke") -> Task:
    return _aime_task(2025, 8192, tier)


@_aime_benchmark(
    name="aime_2025_16k",
    year=2025,
    token_budget=16384,
    dataset_source=AIME_2025_DATASET,
    dataset_revision=AIME_2025_REVISION,
    dataset_splits=("test",),
    license="Apache-2.0",
)
@task
def aime_2025_16k(tier: str = "smoke") -> Task:
    return _aime_task(2025, 16384, tier)

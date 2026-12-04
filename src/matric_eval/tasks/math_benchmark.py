"""MATH (Hendrycks) full test-set benchmark.

The protocol is zero-shot with the maintained Inspect Evals answer-last-line
prompt and the deterministic EleutherAI-style expression exact-match scorer.
No grader model and no SymPy dependency are used, so the score is not a
silent model-judged equivalence variant.
"""

from __future__ import annotations

import random
from typing import Any

from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.model import GenerateConfig
from inspect_evals.math.math import expression_exact_match, math_solver
from inspect_evals.math.utils import record_to_sample as math_record_to_sample

from matric_eval.config import get_sample_count, get_seed
from matric_eval.datasets import load_hf_dataset
from matric_eval.tasks.registry import register_benchmark
from matric_eval.tasks.upstream import INSPECT_EVALS_REVISION

MATH_DATASET = "DigitalLearningGmbH/MATH-lighteval"
MATH_REVISION = "0530c78699ea5e8eb5530600900e1f328b48acad"
MATH_TEST_ARTIFACT_SHA256 = "7dca8d6e41af88ecf82f2b5f36eb5530e083aaaa86ee325f62bd5c31535178c6"
MATH_TOTAL = 5000
MATH_PROTOCOL = "MATH-zero-shot-expression-exact-match-v1"


def record_to_sample(record: dict[str, Any]) -> Sample:
    """Convert a MATH row while retaining level, subject, and solution."""
    sample = math_record_to_sample(record)
    metadata = dict(sample.metadata or {})
    metadata.update(
        {
            "dataset_source": MATH_DATASET,
            "dataset_revision": MATH_REVISION,
            "dataset_artifact_sha256": MATH_TEST_ARTIFACT_SHA256,
            "protocol_version": MATH_PROTOCOL,
        }
    )
    sample.metadata = metadata
    return sample


def _load_math_source() -> list[Sample]:
    return load_hf_dataset(
        MATH_DATASET,
        subset="default",
        split="test",
        revision=MATH_REVISION,
        require_immutable_revision=True,
        record_to_sample=record_to_sample,
    )


def load_math(tier: str = "smoke") -> list[Sample]:
    """Load the complete MATH test set for the requested tier."""
    samples = _load_math_source()
    if len(samples) != MATH_TOTAL:
        raise ValueError(
            f"MATH source must contain {MATH_TOTAL} test problems; found {len(samples)}"
        )
    count = get_sample_count("math", tier)
    if count <= 0:
        return []
    if count >= len(samples):
        return samples
    selected = random.Random(get_seed()).sample(samples, count)
    selected.sort(key=lambda sample: str(sample.id))
    return selected


@register_benchmark(
    name="math",
    description="MATH — 5,000 competition problems, zero-shot expression exact match",
    category="math",
    tier_samples={"smoke": 5, "quick": 100, "full": MATH_TOTAL},
    total_samples=MATH_TOTAL,
    protocol_version=MATH_PROTOCOL,
    dataset_source=MATH_DATASET,
    dataset_revision=MATH_REVISION,
    dataset_configs=("default",),
    dataset_splits=("test",),
    evaluator_source="inspect-evals/math expression_exact_match",
    evaluator_revision=INSPECT_EVALS_REVISION,
    license="MIT",
    access="public",
    source_kind="huggingface",
    release_policy="immutable",
)
@task
def math(tier: str = "smoke") -> Task:
    """Run the full MATH protocol without a model-graded equivalence fallback."""
    return Task(
        dataset=load_math(tier),
        solver=math_solver(fewshot=0, fewshot_seed=get_seed()),
        scorer=expression_exact_match(),
        config=GenerateConfig(temperature=0.5),
        name="math",
        metadata={
            "protocol_version": MATH_PROTOCOL,
            "fewshot": 0,
            "temperature": 0.5,
            "dataset_source": MATH_DATASET,
            "dataset_revision": MATH_REVISION,
            "dataset_artifact_sha256": MATH_TEST_ARTIFACT_SHA256,
            "evaluator_revision": INSPECT_EVALS_REVISION,
        },
    )

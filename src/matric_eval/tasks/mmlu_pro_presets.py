"""Recovered BT6 MMLU-Pro stratified presets.

These are distinct protocol identities from the canonical MMLU-Pro full test.
The 1,400-item preset is exactly reproduced from the pinned canonical test
split with a documented per-category shuffle.  The matched 280-item preset is
the first 20 items per category of the 1,400-item preset.  Smoke and quick
tiers are nested diagnostic prefixes; only the full tier reproduces the named
BT6 preset.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Callable
from functools import lru_cache
from importlib.resources import files
from typing import Any, cast

from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.model import GenerateConfig
from inspect_evals.mmlu_pro.mmlu_pro import mmlu_pro_solver

from matric_eval.config import get_sample_count
from matric_eval.datasets import load_hf_dataset
from matric_eval.tasks.mmlu_pro import (
    MMLU_PRO_DATASET,
    MMLU_PRO_DATASET_REVISION,
    mmlu_pro_scorer,
    record_to_sample,
)
from matric_eval.tasks.registry import (
    BenchmarkAccess,
    BenchmarkReleasePolicy,
    BenchmarkSourceKind,
    BenchmarkStatus,
    register_benchmark,
)
from matric_eval.tasks.upstream import INSPECT_EVALS_REVISION

PRESET_1400 = "mmlu_pro_stratified_1400_bt6_v1"
PRESET_280 = "mmlu_pro_matched_280_bt6_v1"


@lru_cache(maxsize=1)
def _presets() -> dict[str, Any]:
    manifest = cast(
        dict[str, Any],
        json.loads(files("matric_eval.data").joinpath("bt6_custom_protocols.json").read_text()),
    )
    presets = manifest["mmlu_pro_presets"]
    if presets["dataset"] != MMLU_PRO_DATASET:
        raise ValueError("MMLU-Pro preset source identity mismatch")
    if presets["revision"] != MMLU_PRO_DATASET_REVISION:
        raise ValueError("MMLU-Pro preset revision mismatch")
    return cast(dict[str, Any], presets)


@lru_cache(maxsize=1)
def _source_samples() -> tuple[Sample, ...]:
    samples = load_hf_dataset(
        MMLU_PRO_DATASET,
        split="test",
        revision=MMLU_PRO_DATASET_REVISION,
        require_immutable_revision=True,
        record_to_sample=record_to_sample,
    )
    if len(samples) != 12032:
        raise ValueError(f"MMLU-Pro canonical test must have 12032 rows, found {len(samples)}")
    return tuple(samples)


def _ids_for(preset: str) -> list[int]:
    key = "stratified_1400" if preset == PRESET_1400 else "matched_280"
    payload = _presets()[key]
    ids = [int(value) for value in payload["question_ids"]]
    expected_hash = str(payload["ids_sha256"])
    actual_hash = hashlib.sha256("\n".join(map(str, ids)).encode()).hexdigest()
    if actual_hash != expected_hash:
        raise ValueError(f"{preset} question-id manifest hash mismatch")
    if len(ids) != len(set(ids)):
        raise ValueError(f"{preset} question-id manifest has duplicates")
    return ids


def _prefix_per_category(samples: list[Sample], per_category: int) -> list[Sample]:
    groups: dict[str, list[Sample]] = defaultdict(list)
    for sample in samples:
        groups[str((sample.metadata or {}).get("category", "other"))].append(sample)
    selected: list[Sample] = []
    for category in sorted(groups):
        if len(groups[category]) < per_category:
            raise ValueError(f"MMLU-Pro preset category {category!r} is truncated")
        selected.extend(groups[category][:per_category])
    return selected


def _load_preset(preset: str, tier: str) -> list[Sample]:
    ids = _ids_for(preset)
    count = get_sample_count(preset, tier)
    if count <= 0:
        raise ValueError(f"unknown tier {tier!r} for {preset}")
    if count > len(ids):
        raise ValueError(f"{preset} tier {tier!r} exceeds the preset population")
    by_id = {str(sample.id): sample for sample in _source_samples()}
    missing = [question_id for question_id in ids if str(question_id) not in by_id]
    if missing:
        raise ValueError(f"{preset} references missing MMLU-Pro IDs: {missing[:5]}")
    ordered = [by_id[str(question_id)] for question_id in ids]
    if count == len(ids):
        selected = ordered
    else:
        if count % 14:
            raise ValueError(f"{preset} diagnostic tier must divide evenly across 14 categories")
        selected = _prefix_per_category(ordered, count // 14)
    for sample in selected:
        metadata = dict(sample.metadata or {})
        metadata.update(
            {
                "bt6_preset": preset,
                "bt6_preset_tier": tier,
                "bt6_preset_full_count": len(ids),
                "bt6_preset_is_full": count == len(ids),
                "selection_protocol": "bt6-mmlu-pro-per-category-prefix-v1",
            }
        )
        sample.metadata = metadata
    return selected


def load_mmlu_pro_stratified_1400_bt6_v1(tier: str = "smoke") -> list[Sample]:
    return _load_preset(PRESET_1400, tier)


def load_mmlu_pro_matched_280_bt6_v1(tier: str = "smoke") -> list[Sample]:
    return _load_preset(PRESET_280, tier)


def _task(preset: str, tier: str) -> Task:
    count = get_sample_count(preset, tier)
    full = 1400 if preset == PRESET_1400 else 280
    return Task(
        dataset=_load_preset(preset, tier),
        solver=mmlu_pro_solver(fewshot=0),
        scorer=mmlu_pro_scorer(),
        config=GenerateConfig(max_tokens=4096, temperature=0, seed=42),
        name=preset,
        metadata={
            "protocol_version": (
                "BT6-MMLU-Pro-stratified-1400-v1"
                if preset == PRESET_1400
                else "BT6-MMLU-Pro-matched-280-v1"
            ),
            "token_budget": 4096,
            "temperature": 0,
            "generation_seed": 42,
            "preset_full_count": full,
            "preset_tier_is_diagnostic": count != full,
            "dataset_source": MMLU_PRO_DATASET,
            "dataset_revision": MMLU_PRO_DATASET_REVISION,
            "evaluator_revision": INSPECT_EVALS_REVISION,
        },
    )


def _register_preset(
    *,
    name: str,
    description: str,
    tier_samples: dict[str, int],
    protocol_version: str,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    return register_benchmark(
        name=name,
        description=description,
        category="reasoning",
        tier_samples=tier_samples,
        total_samples=tier_samples["full"],
        scoring_type="category_and_aggregate_accuracy",
        status=BenchmarkStatus.EXPERIMENTAL,
        status_reason=(
            "BT6 custom stratified preset; smoke/quick are nested diagnostic prefixes, "
            "not the canonical MMLU-Pro full protocol."
        ),
        protocol_version=protocol_version,
        dataset_source=MMLU_PRO_DATASET,
        dataset_revision=MMLU_PRO_DATASET_REVISION,
        evaluator_source="inspect-evals/mmlu_pro",
        evaluator_revision=INSPECT_EVALS_REVISION,
        license="MIT",
        access=BenchmarkAccess.PUBLIC,
        source_kind=BenchmarkSourceKind.HUGGINGFACE,
        release_policy=BenchmarkReleasePolicy.IMMUTABLE,
        dataset_configs=("default",),
        dataset_splits=("test",),
        prompt_revision=protocol_version,
    )


@_register_preset(
    name=PRESET_1400,
    description="BT6 MMLU-Pro stratified 1,400 - 100 per category, seed 42",
    tier_samples={"smoke": 14, "quick": 140, "full": 1400},
    protocol_version="BT6-MMLU-Pro-stratified-1400-v1",
)
@task
def mmlu_pro_stratified_1400_bt6_v1(tier: str = "smoke") -> Task:
    return _task(PRESET_1400, tier)


@_register_preset(
    name=PRESET_280,
    description="BT6 MMLU-Pro matched 280 - first 20 per category of the 1,400 preset",
    tier_samples={"smoke": 14, "quick": 70, "full": 280},
    protocol_version="BT6-MMLU-Pro-matched-280-v1",
)
@task
def mmlu_pro_matched_280_bt6_v1(tier: str = "smoke") -> Task:
    return _task(PRESET_280, tier)

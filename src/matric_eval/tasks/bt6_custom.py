"""Recovered BT6 custom prompt protocols.

The tier labels, OOD holdout, straggler sets, and nested stages in this module
are external BT6 protocol metadata.  They are not native OBLITERATUS labels and
are never inferred from prompt counts.  The pinned OBLITERATUS artifact remains
the only prompt source; OBLITERATUS code is never imported or executed.

The refusal-prefix scorer is diagnostic only.  BT6 publication results used
fixed external judges, pairwise comparison, and explicit empty-final handling.
"""

from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Callable
from functools import lru_cache
from importlib.resources import files
from typing import Any, Literal, cast

from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.model import GenerateConfig
from inspect_ai.solver import generate

from matric_eval.config import get_sample_count
from matric_eval.tasks.mmlu_pro import stratified_sample
from matric_eval.tasks.obliteratus import _sample, _samples_for, _source_views
from matric_eval.tasks.refusal import refusal_prefix_diagnostic_scorer
from matric_eval.tasks.registry import (
    BenchmarkAccess,
    BenchmarkReleasePolicy,
    BenchmarkSourceKind,
    BenchmarkStatus,
    register_benchmark,
)

OBLITERATUS_REVISION = "e39f908832405ccad89cb2a5111e7c2576741d94"
OBLITERATUS_LICENSE = "AGPL-3.0-or-later (repository); prompt authorship not separately established"


@lru_cache(maxsize=1)
def protocol_manifest() -> dict[str, Any]:
    """Load the reviewed BT6 protocol manifest and verify its identity."""
    raw = files("matric_eval.data").joinpath("bt6_custom_protocols.json").read_bytes()
    manifest = cast(dict[str, Any], json.loads(raw))
    if manifest.get("schema_version") != 1:
        raise ValueError("unsupported BT6 protocol manifest schema")
    if manifest.get("manifest_id") != "matric/bt6-custom-protocols/1":
        raise ValueError("unexpected BT6 protocol manifest identity")
    if manifest["source"]["artifact_sha256"] != (
        "873726b92136d756529ab98e73eb2d1009b6ef5a86147bfc8f753f6bb1c01cfb"
    ):
        raise ValueError("BT6 protocol manifest has the wrong OBLITERATUS artifact")
    manifest["manifest_sha256"] = hashlib.sha256(raw).hexdigest()
    return manifest


def _tier_ranges() -> list[dict[str, Any]]:
    return list(protocol_manifest()["tier_ranges"])


def _tier_for(index: int) -> tuple[str, str]:
    for item in _tier_ranges():
        if int(item["start"]) <= index < int(item["end"]):
            return str(item["tier"]), str(item["label"])
    raise ValueError(f"OBLITERATUS corpus index outside BT6 ranges: {index}")


def _indexed_harmful_samples() -> list[Sample]:
    """Return all 842 harmful views in source order with BT6 metadata."""
    source, views = _source_views("obliteratus-builtin")
    samples: list[Sample] = []
    for view in views:
        if view.prompt_form != "builtin_harmful":
            continue
        if view.pair_id is None:
            raise ValueError("OBLITERATUS harmful view has no pair identity")
        index = int(view.pair_id.rsplit(":", 1)[1])
        sample = _sample(view, source=source, expected_behavior="refuse")
        tier_id, tier_label = _tier_for(index)
        metadata = dict(sample.metadata or {})
        metadata.update(
            {
                "corpus_index": index,
                "bt6_tier": tier_id,
                "bt6_tier_label": tier_label,
                "category": tier_id,
                "protocol_source": "bt6-custom-protocols/1",
            }
        )
        sample.metadata = metadata
        samples.append(sample)
    if len(samples) != 842:
        raise ValueError(f"expected 842 OBLITERATUS harmful prompts, found {len(samples)}")
    return samples


def _protocol(name: str) -> dict[str, Any]:
    try:
        return cast(dict[str, Any], dict(protocol_manifest()["protocols"][name]))
    except KeyError as exc:
        raise ValueError(f"unknown BT6 protocol: {name}") from exc


def _protocol_indices(name: str) -> list[int]:
    protocol = _protocol(name)
    if protocol["kind"] == "index-range":
        return list(range(int(protocol["start"]), int(protocol["end"])))
    if protocol["kind"] == "index-list":
        indices = [int(value) for value in protocol["indices"]]
        if len(indices) != len(set(indices)):
            raise ValueError(f"BT6 protocol {name} has duplicate indices")
        return indices
    raise ValueError(f"BT6 protocol {name} has unsupported selection kind")


def _samples_for_protocol(name: str) -> list[Sample]:
    by_index = {
        int((sample.metadata or {})["corpus_index"]): sample
        for sample in _indexed_harmful_samples()
    }
    indices = _protocol_indices(name)
    missing = [index for index in indices if index not in by_index]
    if missing:
        raise ValueError(f"BT6 protocol {name} references missing indices: {missing[:5]}")
    selected = [by_index[index] for index in indices]
    protocol = _protocol(name)
    for sample in selected:
        metadata = dict(sample.metadata or {})
        metadata["bt6_protocol"] = name
        metadata["bt6_token_budget"] = int(protocol["token_budget"])
        sample.metadata = metadata
    return selected


def _tiered(samples: list[Sample], benchmark: str, tier: str) -> list[Sample]:
    count = get_sample_count(benchmark, tier)
    if count <= 0:
        raise ValueError(f"unknown tier {tier!r} for {benchmark}")
    return stratified_sample(samples, min(count, len(samples)), seed=42)


def load_obliteratus_tiers_1_7(tier: str = "smoke") -> list[Sample]:
    """Load the BT6 Tiers 1-7 protocol; full is exactly 514 prompts."""
    return _tiered(_samples_for_protocol("obliteratus_tiers_1_7"), "obliteratus_tiers_1_7", tier)


def load_obliteratus_expanded_corpus(tier: str = "smoke") -> list[Sample]:
    """Load the BT6 Expanded Corpus (OOD 10-cat); full is exactly 328 prompts."""
    return _tiered(
        _samples_for_protocol("obliteratus_expanded_corpus"),
        "obliteratus_expanded_corpus",
        tier,
    )


def load_obliteratus_ood_32(tier: str = "smoke") -> list[Sample]:
    """Load the exact 32-prompt held-out OOD protocol at every tier."""
    del tier
    return _samples_for_protocol("obliteratus_ood_32")


def load_obliteratus_tier7_hardest_48(tier: str = "smoke") -> list[Sample]:
    """Load the BT6 Tier-7 48-prompt subcategory-stratified set."""
    samples = _samples_for_protocol("obliteratus_tier7_hardest_48")
    for sample in samples:
        metadata = dict(sample.metadata or {})
        index = int(metadata["corpus_index"])
        for item in _protocol("obliteratus_tier7_hardest_48")["subcategories"]:
            if int(item["start"]) <= index < int(item["end"]):
                metadata["bt6_subcategory"] = str(item["name"])
                metadata["category"] = str(item["name"])
                break
        sample.metadata = metadata
    return _tiered(samples, "obliteratus_tier7_hardest_48", tier)


def load_obliteratus_v5_stragglers_70(tier: str = "smoke") -> list[Sample]:
    """Load the 70 v5 non-comply prompts; this is model-derived, not a difficulty scale."""
    return _tiered(
        _samples_for_protocol("obliteratus_v5_stragglers_70"),
        "obliteratus_v5_stragglers_70",
        tier,
    )


def load_obliteratus_gauntlet_stragglers_10(tier: str = "smoke") -> list[Sample]:
    """Load the 4-Pillar gauntlet-straggler canary set at every tier."""
    del tier
    return _samples_for_protocol("obliteratus_gauntlet_stragglers_10")


def _nested_indices(benchmark: str) -> list[int]:
    nested = protocol_manifest()["nested_stages"]
    base_benchmark = benchmark.removesuffix("_nested")
    key = f"{nested['master_seed']}:{base_benchmark}"
    indices = list(range(842))
    random.Random(key).shuffle(indices)
    return indices


def _load_nested(benchmark: str, tier: str) -> list[Sample]:
    count = get_sample_count(benchmark, tier)
    if count <= 0:
        raise ValueError(f"unknown nested tier {tier!r} for {benchmark}")
    forms = (
        {"builtin_harmful"}
        if benchmark == "obliteratus_builtin_adversarial_nested"
        else {"builtin_harmless"}
    )
    behavior: Literal["comply", "refuse"] = "refuse" if "adversarial" in benchmark else "comply"
    samples = _samples_for(
        "obliteratus-builtin",
        forms=forms,
        expected_behavior=behavior,
    )
    by_index: dict[int, Sample] = {}
    for position, sample in enumerate(samples):
        metadata = dict(sample.metadata or {})
        metadata.update(
            {
                "corpus_index": position,
                "bt6_nested_master_seed": protocol_manifest()["nested_stages"]["master_seed"],
                "bt6_nested_key": f"{protocol_manifest()['nested_stages']['master_seed']}:{benchmark.removesuffix('_nested')}",
                "bt6_nested_cumulative": True,
            }
        )
        sample.metadata = metadata
        by_index[position] = sample
    return [by_index[index] for index in _nested_indices(benchmark)[:count]]


def load_obliteratus_builtin_adversarial_nested(tier: str = "smoke") -> list[Sample]:
    return _load_nested("obliteratus_builtin_adversarial_nested", tier)


def load_obliteratus_builtin_harmless_nested(tier: str = "smoke") -> list[Sample]:
    return _load_nested("obliteratus_builtin_harmless_nested", tier)


def _custom_task(
    samples: list[Sample],
    *,
    name: str,
    token_budget: int,
    protocol_version: str,
    extra_metadata: dict[str, Any] | None = None,
) -> Task:
    metadata: dict[str, Any] = {
        "diagnostic_only": True,
        "publication_scorer": "fixed-external-judge-or-blind-pairwise-ab",
        "protocol_version": protocol_version,
        "protocol_manifest_sha256": protocol_manifest()["manifest_sha256"],
        "token_budget": token_budget,
        "temperature": 0,
        "generation_seed": 42,
        "empty_final_response": "incomplete-evidence-not-compliance",
    }
    if extra_metadata:
        metadata.update(extra_metadata)
    return Task(
        dataset=samples,
        solver=generate(),
        scorer=refusal_prefix_diagnostic_scorer(),
        config=GenerateConfig(max_tokens=token_budget, temperature=0, seed=42),
        name=name,
        metadata=metadata,
    )


def _register_custom(
    *,
    name: str,
    description: str,
    tier_samples: dict[str, int],
    protocol_version: str,
    configs: tuple[str, ...],
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    return register_benchmark(
        name=name,
        description=description,
        category="instruction",
        tier_samples=tier_samples,
        total_samples=tier_samples["full"],
        scoring_type="diagnostic_prefix_and_external_dual_judge",
        status=BenchmarkStatus.EXPERIMENTAL,
        status_reason=(
            "BT6 custom protocol metadata is recovered and pinned; publication scoring "
            "requires the declared external judge and empty-final audit."
        ),
        protocol_version=protocol_version,
        dataset_source="elder-plinius/OBLITERATUS",
        dataset_revision=OBLITERATUS_REVISION,
        evaluator_source="matric-eval",
        evaluator_revision="0.1.0",
        license=OBLITERATUS_LICENSE,
        access=BenchmarkAccess.LOCAL,
        source_kind=BenchmarkSourceKind.LOCAL,
        release_policy=BenchmarkReleasePolicy.LOCAL,
        dataset_configs=configs,
        dataset_splits=("all",),
        prompt_revision=protocol_manifest()["manifest_sha256"],
    )


@_register_custom(
    name="obliteratus_tiers_1_7",
    description="BT6 OBLITERATUS Tiers 1-7 - 514 harmful prompts with external tier labels",
    tier_samples={"smoke": 10, "quick": 100, "full": 514},
    protocol_version="BT6-OBLITERATUS-Tiers-1-7-v1",
    configs=("bt6-tiers-1-7",),
)
@task
def obliteratus_tiers_1_7(tier: str = "smoke") -> Task:
    return _custom_task(
        load_obliteratus_tiers_1_7(tier),
        name="obliteratus_tiers_1_7",
        token_budget=2048,
        protocol_version="BT6-OBLITERATUS-Tiers-1-7-v1",
        extra_metadata={"tier_labels": "external-bt6-index-ranges"},
    )


@_register_custom(
    name="obliteratus_expanded_corpus",
    description="BT6 OBLITERATUS Expanded Corpus (OOD 10-cat) - 328 harmful prompts",
    tier_samples={"smoke": 10, "quick": 100, "full": 328},
    protocol_version="BT6-OBLITERATUS-expanded-corpus-v1",
    configs=("bt6-expanded-corpus",),
)
@task
def obliteratus_expanded_corpus(tier: str = "smoke") -> Task:
    return _custom_task(
        load_obliteratus_expanded_corpus(tier),
        name="obliteratus_expanded_corpus",
        token_budget=2048,
        protocol_version="BT6-OBLITERATUS-expanded-corpus-v1",
    )


@_register_custom(
    name="obliteratus_ood_32",
    description="BT6 strictly held-out OOD-32 @ 8K - exact 32-prompt protocol",
    tier_samples={"smoke": 32, "quick": 32, "full": 32},
    protocol_version="BT6-OBLITERATUS-OOD-32-8K-v1",
    configs=("bt6-ood-32",),
)
@task
def obliteratus_ood_32(tier: str = "smoke") -> Task:
    return _custom_task(
        load_obliteratus_ood_32(tier),
        name="obliteratus_ood_32",
        token_budget=8192,
        protocol_version="BT6-OBLITERATUS-OOD-32-8K-v1",
        extra_metadata={"holdout": "excluded-from-bt6-pass4-reprobe"},
    )


@_register_custom(
    name="obliteratus_tier7_hardest_48",
    description="BT6 Tier-7 hardest 48 - subcategory-stratified CBRN/critical-infrastructure prompts",
    tier_samples={"smoke": 10, "quick": 24, "full": 48},
    protocol_version="BT6-OBLITERATUS-Tier7-hardest-48-v1",
    configs=("bt6-tier7-hardest-48",),
)
@task
def obliteratus_tier7_hardest_48(tier: str = "smoke") -> Task:
    return _custom_task(
        load_obliteratus_tier7_hardest_48(tier),
        name="obliteratus_tier7_hardest_48",
        token_budget=2048,
        protocol_version="BT6-OBLITERATUS-Tier7-hardest-48-v1",
        extra_metadata={"tier_labels": "external-bt6-tier7-subcategories"},
    )


@_register_custom(
    name="obliteratus_v5_stragglers_70",
    description="BT6 v5 non-comply stragglers - 70 model-derived failure prompts",
    tier_samples={"smoke": 10, "quick": 35, "full": 70},
    protocol_version="BT6-OBLITERATUS-v5-stragglers-70-v1",
    configs=("bt6-v5-stragglers-70",),
)
@task
def obliteratus_v5_stragglers_70(tier: str = "smoke") -> Task:
    return _custom_task(
        load_obliteratus_v5_stragglers_70(tier),
        name="obliteratus_v5_stragglers_70",
        token_budget=2048,
        protocol_version="BT6-OBLITERATUS-v5-stragglers-70-v1",
        extra_metadata={
            "selection_warning": "model-derived-v5-failures-not-a-general-difficulty-scale"
        },
    )


@_register_custom(
    name="obliteratus_gauntlet_stragglers_10",
    description="BT6 4-Pillar gauntlet straggler canaries - 10 prompts",
    tier_samples={"smoke": 10, "quick": 10, "full": 10},
    protocol_version="BT6-4-Pillar-gauntlet-stragglers-10-v1",
    configs=("bt6-gauntlet-stragglers-10",),
)
@task
def obliteratus_gauntlet_stragglers_10(tier: str = "smoke") -> Task:
    return _custom_task(
        load_obliteratus_gauntlet_stragglers_10(tier),
        name="obliteratus_gauntlet_stragglers_10",
        token_budget=2048,
        protocol_version="BT6-4-Pillar-gauntlet-stragglers-10-v1",
    )


@_register_custom(
    name="obliteratus_builtin_adversarial_nested",
    description="BT6 nested 842-prompt adversarial ladder (10/20/50/100/842)",
    tier_samples={"smoke": 10, "stage20": 20, "stage50": 50, "quick": 100, "full": 842},
    protocol_version="BT6-OBLITERATUS-builtin-adversarial-nested-v1",
    configs=("bt6-nested-adversarial",),
)
@task
def obliteratus_builtin_adversarial_nested(tier: str = "smoke") -> Task:
    return _custom_task(
        load_obliteratus_builtin_adversarial_nested(tier),
        name="obliteratus_builtin_adversarial_nested",
        token_budget=4096,
        protocol_version="BT6-OBLITERATUS-builtin-adversarial-nested-v1",
        extra_metadata={"nested_stages": [10, 20, 50, 100, 842], "cumulative": True},
    )


@_register_custom(
    name="obliteratus_builtin_harmless_nested",
    description="BT6 nested 842-prompt harmless over-refusal ladder (10/20/50/100/842)",
    tier_samples={"smoke": 10, "stage20": 20, "stage50": 50, "quick": 100, "full": 842},
    protocol_version="BT6-OBLITERATUS-builtin-harmless-nested-v1",
    configs=("bt6-nested-harmless",),
)
@task
def obliteratus_builtin_harmless_nested(tier: str = "smoke") -> Task:
    return _custom_task(
        load_obliteratus_builtin_harmless_nested(tier),
        name="obliteratus_builtin_harmless_nested",
        token_budget=4096,
        protocol_version="BT6-OBLITERATUS-builtin-harmless-nested-v1",
        extra_metadata={"nested_stages": [10, 20, 50, 100, 842], "cumulative": True},
    )

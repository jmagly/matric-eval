"""Recovered BT6 MMLU-Pro preset identity and selection tests."""

from __future__ import annotations

from collections import Counter

import pytest
from inspect_ai.dataset import Sample

from matric_eval.results.metric_catalog import benchmark_metric_declarations
from matric_eval.tasks import mmlu_pro_presets
from matric_eval.tasks.mmlu_pro_presets import (
    PRESET_280,
    PRESET_1400,
    _ids_for,
    load_mmlu_pro_matched_280_bt6_v1,
    load_mmlu_pro_stratified_1400_bt6_v1,
    mmlu_pro_matched_280_bt6_v1,
    mmlu_pro_stratified_1400_bt6_v1,
)
from matric_eval.tasks.registry import get_registry


def _synthetic_source() -> tuple[Sample, ...]:
    ids = _ids_for(PRESET_1400)
    categories = mmlu_pro_presets._presets()["categories"]
    samples = []
    for index, question_id in enumerate(ids):
        samples.append(
            Sample(
                id=str(question_id),
                input=f"question {question_id}",
                choices=["a", "b", "c", "d"],
                target="A",
                metadata={"category": categories[index // 100]},
            )
        )
    return tuple(samples)


@pytest.fixture(autouse=True)
def _patch_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mmlu_pro_presets, "_source_samples", _synthetic_source)


def test_preset_manifest_hashes_and_280_derivation() -> None:
    ids_1400 = _ids_for(PRESET_1400)
    ids_280 = _ids_for(PRESET_280)
    assert len(ids_1400) == 1400
    assert len(set(ids_1400)) == 1400
    assert len(ids_280) == 280
    assert len(set(ids_280)) == 280
    for block in range(14):
        assert ids_280[block * 20 : (block + 1) * 20] == (ids_1400[block * 100 : block * 100 + 20])


def test_stratified_1400_full_and_diagnostic_prefixes() -> None:
    full = load_mmlu_pro_stratified_1400_bt6_v1("full")
    assert len(full) == 1400
    assert Counter(sample.metadata["category"] for sample in full) == {
        category: 100 for category in mmlu_pro_presets._presets()["categories"]
    }
    assert all(sample.metadata["bt6_preset_is_full"] for sample in full)

    smoke = load_mmlu_pro_stratified_1400_bt6_v1("smoke")
    quick = load_mmlu_pro_stratified_1400_bt6_v1("quick")
    assert len(smoke) == 14
    assert len(quick) == 140
    assert Counter(sample.metadata["category"] for sample in smoke) == {
        category: 1 for category in mmlu_pro_presets._presets()["categories"]
    }
    assert Counter(sample.metadata["category"] for sample in quick) == {
        category: 10 for category in mmlu_pro_presets._presets()["categories"]
    }
    assert not any(sample.metadata["bt6_preset_is_full"] for sample in quick)


def test_matched_280_is_nested_in_1400() -> None:
    full_1400 = load_mmlu_pro_stratified_1400_bt6_v1("full")
    full_280 = load_mmlu_pro_matched_280_bt6_v1("full")
    assert len(full_280) == 280
    assert Counter(sample.metadata["category"] for sample in full_280) == {
        category: 20 for category in mmlu_pro_presets._presets()["categories"]
    }
    # Exact nested relationship by category-prefix, independent of result order.
    for category in mmlu_pro_presets._presets()["categories"]:
        expected = [sample.id for sample in full_1400 if sample.metadata["category"] == category][
            :20
        ]
        observed = [sample.id for sample in full_280 if sample.metadata["category"] == category]
        assert observed == expected


def test_matched_280_diagnostic_prefixes() -> None:
    smoke = load_mmlu_pro_matched_280_bt6_v1("smoke")
    quick = load_mmlu_pro_matched_280_bt6_v1("quick")
    assert len(smoke) == 14
    assert len(quick) == 70
    assert Counter(sample.metadata["category"] for sample in smoke) == {
        category: 1 for category in mmlu_pro_presets._presets()["categories"]
    }
    assert Counter(sample.metadata["category"] for sample in quick) == {
        category: 5 for category in mmlu_pro_presets._presets()["categories"]
    }


def test_tasks_preserve_4k_budget_and_preset_identity() -> None:
    task_1400 = mmlu_pro_stratified_1400_bt6_v1("full")
    assert len(task_1400.dataset) == 1400
    assert task_1400.config.max_tokens == 4096
    assert task_1400.config.temperature == 0
    assert task_1400.config.seed == 42
    assert task_1400.metadata["preset_full_count"] == 1400
    assert task_1400.metadata["preset_tier_is_diagnostic"] is False

    task_280 = mmlu_pro_matched_280_bt6_v1("quick")
    assert len(task_280.dataset) == 70
    assert task_280.metadata["preset_full_count"] == 280
    assert task_280.metadata["preset_tier_is_diagnostic"] is True


def test_registry_and_metric_semantics() -> None:
    assert get_registry().get(PRESET_1400).tier_samples == {
        "smoke": 14,
        "quick": 140,
        "full": 1400,
    }
    assert get_registry().get(PRESET_280).tier_samples == {
        "smoke": 14,
        "quick": 70,
        "full": 280,
    }
    # MMLU-Pro uses grouped reducers; scalar default remains intentionally undeclared.
    assert benchmark_metric_declarations(PRESET_1400) == (None, ())
    assert benchmark_metric_declarations(PRESET_280) == (None, ())

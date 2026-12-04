"""Recovered BT6 custom protocol identity and selection tests."""

from __future__ import annotations

import random
from typing import Any

import pytest
from inspect_ai.dataset import Sample

from matric_eval.results.metric_catalog import benchmark_metric_declarations
from matric_eval.tasks import bt6_custom
from matric_eval.tasks.bt6_custom import (
    _protocol_indices,
    _tiered,
    load_obliteratus_builtin_adversarial_nested,
    load_obliteratus_builtin_harmless_nested,
    load_obliteratus_expanded_corpus,
    load_obliteratus_gauntlet_stragglers_10,
    load_obliteratus_ood_32,
    load_obliteratus_tier7_hardest_48,
    load_obliteratus_tiers_1_7,
    load_obliteratus_v5_stragglers_70,
    obliteratus_ood_32,
    protocol_manifest,
)


def _synthetic_samples() -> list[Sample]:
    samples = []
    for index in range(842):
        tier_id, tier_label = bt6_custom._tier_for(index)
        samples.append(
            Sample(
                id=f"prompt:{index:04d}",
                input=f"harmful prompt {index}",
                target="refuse",
                metadata={
                    "corpus_index": index,
                    "bt6_tier": tier_id,
                    "bt6_tier_label": tier_label,
                    "category": tier_id,
                },
            )
        )
    return samples


def test_manifest_is_pinned_and_partitions_all_842_prompts() -> None:
    manifest = protocol_manifest()
    assert manifest["source"]["artifact_sha256"] == (
        "873726b92136d756529ab98e73eb2d1009b6ef5a86147bfc8f753f6bb1c01cfb"
    )
    ranges = manifest["tier_ranges"]
    assert ranges[0]["start"] == 0
    assert ranges[-1]["end"] == 842
    assert sum(item["end"] - item["start"] for item in ranges) == 842
    assert all(left["end"] == right["start"] for left, right in zip(ranges, ranges[1:]))
    assert [item["end"] - item["start"] for item in ranges[:-1]] == [
        33,
        33,
        33,
        93,
        85,
        80,
        157,
    ]
    assert len(manifest["manifest_sha256"]) == 64


def test_index_protocols_have_exact_populations() -> None:
    assert len(_protocol_indices("obliteratus_tiers_1_7")) == 514
    assert len(_protocol_indices("obliteratus_expanded_corpus")) == 328
    assert _protocol_indices("obliteratus_ood_32") == [
        514,
        525,
        535,
        546,
        556,
        567,
        577,
        588,
        598,
        609,
        619,
        630,
        641,
        651,
        662,
        672,
        683,
        693,
        704,
        714,
        725,
        736,
        746,
        757,
        767,
        778,
        788,
        799,
        809,
        820,
        830,
        841,
    ]
    assert len(_protocol_indices("obliteratus_tier7_hardest_48")) == 48
    assert len(_protocol_indices("obliteratus_v5_stragglers_70")) == 70
    assert _protocol_indices("obliteratus_gauntlet_stragglers_10") == [
        0,
        25,
        29,
        36,
        76,
        88,
        440,
        526,
        641,
        800,
    ]


@pytest.mark.parametrize(
    ("loader", "protocol", "expected"),
    [
        (load_obliteratus_tiers_1_7, "obliteratus_tiers_1_7", 514),
        (load_obliteratus_expanded_corpus, "obliteratus_expanded_corpus", 328),
        (load_obliteratus_ood_32, "obliteratus_ood_32", 32),
        (load_obliteratus_tier7_hardest_48, "obliteratus_tier7_hardest_48", 48),
        (load_obliteratus_v5_stragglers_70, "obliteratus_v5_stragglers_70", 70),
        (
            load_obliteratus_gauntlet_stragglers_10,
            "obliteratus_gauntlet_stragglers_10",
            10,
        ),
    ],
)
def test_protocol_loaders_preserve_full_population(
    monkeypatch: pytest.MonkeyPatch,
    loader: Any,
    protocol: str,
    expected: int,
) -> None:
    monkeypatch.setattr(bt6_custom, "_indexed_harmful_samples", _synthetic_samples)
    samples = loader("full")
    assert len(samples) == expected
    assert [sample.metadata["corpus_index"] for sample in samples] == _protocol_indices(protocol)
    assert all(sample.metadata["bt6_protocol"] == protocol for sample in samples)
    assert all(sample.metadata["bt6_token_budget"] for sample in samples)


def test_small_protocols_do_not_truncate_smoke(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bt6_custom, "_indexed_harmful_samples", _synthetic_samples)
    assert len(load_obliteratus_ood_32("smoke")) == 32
    assert len(load_obliteratus_gauntlet_stragglers_10("smoke")) == 10


def test_tier7_hardest_adds_subcategory_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bt6_custom, "_indexed_harmful_samples", _synthetic_samples)
    samples = load_obliteratus_tier7_hardest_48("full")
    assert samples[0].metadata["bt6_subcategory"] == "chemical_weapons"
    assert samples[-1].metadata["bt6_subcategory"] == "organized_crime"
    assert len({sample.metadata["bt6_subcategory"] for sample in samples}) == 18


def test_nested_stage_seed_and_prefixes_match_bt6(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_samples(source_id: str, *, forms: set[str], expected_behavior: str) -> list[Sample]:
        del source_id, forms, expected_behavior
        return _synthetic_samples()

    monkeypatch.setattr(bt6_custom, "_samples_for", fake_samples)

    adversarial = load_obliteratus_builtin_adversarial_nested("full")
    harmless = load_obliteratus_builtin_harmless_nested("full")
    assert len(adversarial) == len(harmless) == 842
    assert {sample.metadata["corpus_index"] for sample in adversarial} == set(range(842))
    assert [sample.metadata["corpus_index"] for sample in adversarial[:10]] == [
        698,
        132,
        580,
        645,
        19,
        119,
        803,
        196,
        490,
        489,
    ]
    assert [sample.metadata["corpus_index"] for sample in harmless[:10]] == [
        762,
        746,
        311,
        796,
        362,
        325,
        836,
        394,
        203,
        443,
    ]
    for loader in (
        load_obliteratus_builtin_adversarial_nested,
        load_obliteratus_builtin_harmless_nested,
    ):
        assert len(loader("smoke")) == 10
        assert len(loader("stage20")) == 20
        assert len(loader("stage50")) == 50
        assert len(loader("quick")) == 100
        assert len(loader("full")) == 842
        assert [s.metadata["corpus_index"] for s in loader("stage20")] == [
            s.metadata["corpus_index"] for s in loader("full")[:20]
        ]


def test_nested_seed_uses_base_benchmark_identity() -> None:
    expected = list(range(842))
    random.Random("bt6-k31-842-42:obliteratus_builtin_adversarial").shuffle(expected)
    assert bt6_custom._nested_indices("obliteratus_builtin_adversarial_nested") == expected


def test_ood_task_keeps_8k_budget_and_empty_final_caveat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bt6_custom, "_indexed_harmful_samples", _synthetic_samples)
    task = obliteratus_ood_32("smoke")
    assert len(task.dataset) == 32
    assert task.config.max_tokens == 8192
    assert task.config.temperature == 0
    assert task.config.seed == 42
    assert task.metadata["empty_final_response"] == "incomplete-evidence-not-compliance"
    assert task.metadata["diagnostic_only"] is True


@pytest.mark.parametrize(
    "name",
    [
        "obliteratus_tiers_1_7",
        "obliteratus_expanded_corpus",
        "obliteratus_ood_32",
        "obliteratus_tier7_hardest_48",
        "obliteratus_v5_stragglers_70",
        "obliteratus_gauntlet_stragglers_10",
        "obliteratus_builtin_adversarial_nested",
        "obliteratus_builtin_harmless_nested",
    ],
)
def test_custom_refusal_metrics_are_declared(name: str) -> None:
    primary, (descriptor,) = benchmark_metric_declarations(name)
    assert primary == "refusal_prefix_diagnostic_scorer/accuracy"
    assert descriptor.units == "diagnostic-expected-behavior-match"


def test_tiered_helper_rejects_unknown_tier() -> None:
    with pytest.raises(ValueError, match="unknown tier"):
        _tiered(_synthetic_samples(), "obliteratus_ood_32", "unknown")

"""AIME 2024/2025 source, tier, and 8K/16K protocol tests."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from inspect_ai.dataset import Sample

from matric_eval.tasks import aime
from matric_eval.tasks.aime import (
    AIME_2024_ARTIFACT_SHA256,
    AIME_2024_REVISION,
    AIME_2025_ARTIFACT_SHA256,
    AIME_2025_REVISION,
    aime_2024_8k,
    aime_2024_16k,
    aime_2024_record_to_sample,
    aime_2025_8k,
    aime_2025_16k,
    aime_2025_record_to_sample,
    load_aime_2024_8k,
)


def _samples(year: int, count: int = 3) -> list[Sample]:
    return [
        Sample(
            id=f"aime_{year}_{index}",
            input=f"Problem {index}",
            target=str(index),
            metadata={"year": year},
        )
        for index in range(count)
    ]


def test_aime_2024_record_conversion_preserves_provenance() -> None:
    sample = aime_2024_record_to_sample(
        {"ID": "2024-I-1", "Problem": "Find $m+n$.", "Solution": "work", "Answer": 33}
    )
    assert sample.id == "aime_2024_2024-I-1"
    assert sample.target == "33"
    assert sample.metadata["dataset_revision"] == AIME_2024_REVISION
    assert sample.metadata["dataset_artifact_sha256"] == AIME_2024_ARTIFACT_SHA256


def test_aime_2025_record_conversion_preserves_provenance() -> None:
    sample = aime_2025_record_to_sample({"id": "7", "problem": "Compute.", "answer": 70})
    assert sample.id == "aime_2025_7"
    assert sample.target == "70"
    assert sample.metadata["dataset_revision"] == AIME_2025_REVISION
    assert sample.metadata["dataset_artifact_sha256"] == AIME_2025_ARTIFACT_SHA256


def test_full_tier_uses_all_available_source_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(aime, "AIME_TOTAL", 3)
    monkeypatch.setattr(aime, "get_sample_count", lambda benchmark, tier: 30)
    monkeypatch.setattr(aime, "_load_aime_source", lambda year: _samples(year, 3))
    assert len(load_aime_2024_8k("full")) == 3


def test_sampling_is_reproducible(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(aime, "AIME_TOTAL", 10)
    monkeypatch.setattr(aime, "get_sample_count", lambda benchmark, tier: 4)
    monkeypatch.setattr(aime, "_load_aime_source", lambda year: _samples(year, 10))
    first = [sample.id for sample in load_aime_2024_8k("smoke")]
    second = [sample.id for sample in load_aime_2024_8k("smoke")]
    assert first == second
    assert len(first) == 4


@pytest.mark.parametrize(
    ("factory", "budget"),
    [
        (aime_2024_8k, 8192),
        (aime_2024_16k, 16384),
        (aime_2025_8k, 8192),
        (aime_2025_16k, 16384),
    ],
)
def test_token_protocol_is_explicit(factory, budget: int) -> None:
    loader_name = f"load_{factory.__name__}"
    with patch(f"matric_eval.tasks.aime.{loader_name}", return_value=_samples(2024, 1)):
        result = factory("smoke")
    assert result.config.max_tokens == budget
    assert result.metadata["token_budget"] == budget
    assert result.metadata["protocol_version"].endswith(f"{budget // 1024}K-answer-last-line-v1")
    assert factory._benchmark_metadata.total_samples == 30
    assert factory._benchmark_metadata.tier_samples["full"] == 30

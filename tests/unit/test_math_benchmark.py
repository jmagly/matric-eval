"""MATH full-set protocol tests."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from inspect_ai.dataset import Sample

from matric_eval.tasks import math_benchmark
from matric_eval.tasks.math_benchmark import (
    MATH_REVISION,
    MATH_TEST_ARTIFACT_SHA256,
    load_math,
    math,
    record_to_sample,
)


def test_record_conversion_extracts_boxed_answer_and_metadata() -> None:
    sample = record_to_sample(
        {
            "problem": "What is $6\\times 7$? Provide \\boxed{42}.",
            "level": "Level 2",
            "type": "Prealgebra",
            "solution": "The product is \\boxed{42}.",
        }
    )
    assert sample.target == "42"
    assert sample.metadata["level"] == "2"
    assert sample.metadata["subject"] == "prealgebra"
    assert sample.metadata["dataset_revision"] == MATH_REVISION
    assert sample.metadata["dataset_artifact_sha256"] == MATH_TEST_ARTIFACT_SHA256


def test_full_tier_uses_all_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    samples = [
        Sample(id=f"math_{index}", input=f"Problem {index}", target=str(index))
        for index in range(3)
    ]
    monkeypatch.setattr(math_benchmark, "MATH_TOTAL", 3)
    monkeypatch.setattr(math_benchmark, "get_sample_count", lambda benchmark, tier: 5000)
    monkeypatch.setattr(math_benchmark, "_load_math_source", lambda: samples)
    assert load_math("full") == samples


def test_sampling_is_reproducible(monkeypatch: pytest.MonkeyPatch) -> None:
    samples = [
        Sample(id=f"math_{index}", input=f"Problem {index}", target=str(index))
        for index in range(10)
    ]
    monkeypatch.setattr(math_benchmark, "MATH_TOTAL", 10)
    monkeypatch.setattr(math_benchmark, "get_sample_count", lambda benchmark, tier: 4)
    monkeypatch.setattr(math_benchmark, "_load_math_source", lambda: samples)
    first = [sample.id for sample in load_math("smoke")]
    second = [sample.id for sample in load_math("smoke")]
    assert first == second
    assert len(first) == 4


def test_math_task_metadata_and_registration() -> None:
    sample = Sample(id="math_fixture", input="Problem", target="42")
    with patch("matric_eval.tasks.math_benchmark.load_math", return_value=[sample]):
        result = math("smoke")
    assert result.name == "math"
    assert result.metadata["protocol_version"] == math_benchmark.MATH_PROTOCOL
    assert result.metadata["fewshot"] == 0
    assert math._benchmark_metadata.total_samples == 5000
    assert math._benchmark_metadata.tier_samples["full"] == 5000
    assert math._benchmark_metadata.dataset_revision == MATH_REVISION

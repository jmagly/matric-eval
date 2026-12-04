"""Drift checks between public reasoning task pins and the source catalog."""

from __future__ import annotations

import pytest

from matric_eval.data.catalog import get_source
from matric_eval.tasks.aime import (
    AIME_2024_DATASET,
    AIME_2024_REVISION,
    AIME_2025_DATASET,
    AIME_2025_REVISION,
)
from matric_eval.tasks.bbh import BBH_DATASET, BBH_REVISION
from matric_eval.tasks.gpqa import GPQA_DATASET, GPQA_DATASET_REVISION
from matric_eval.tasks.math_benchmark import MATH_DATASET, MATH_REVISION


@pytest.mark.parametrize(
    ("source_id", "repo", "revision"),
    [
        ("aime_2024", AIME_2024_DATASET, AIME_2024_REVISION),
        ("aime_2025", AIME_2025_DATASET, AIME_2025_REVISION),
        ("math", MATH_DATASET, MATH_REVISION),
        ("bbh", BBH_DATASET, BBH_REVISION),
        ("gpqa", GPQA_DATASET, GPQA_DATASET_REVISION),
    ],
)
def test_task_pins_match_catalog(source_id: str, repo: str, revision: str) -> None:
    source = get_source(source_id)
    assert source.upstream["repo"] == repo
    assert source.upstream["revision"] == revision
    assert source.upstream["revision_status"] == "resolved"


@pytest.mark.parametrize("source_id", ["aime_2024", "aime_2025", "math", "bbh"])
def test_public_reasoning_sources_are_mapped(source_id: str) -> None:
    source = get_source(source_id)
    assert source.access["status"] == "public"
    assert source.acquisition["status"] == "mapped"
    assert source.files
    for item in source.files:
        assert f"/resolve/{source.upstream['revision']}/" in item["url"]
        if item["purpose"] == "data":
            assert item["expected_sha256"]


def test_bbh_catalog_maps_all_task_data_but_not_prompt_corpus() -> None:
    source = get_source("bbh")
    assert len(source.files) == 27
    assert len(source.configurations) == 27
    assert len(source.splits) == 27
    assert not any(item["path"].startswith("few_shot_prompts/") for item in source.files)


def test_gpqa_catalog_preserves_gate_and_hash_verified_mirror() -> None:
    source = get_source("gpqa")
    assert source.access["status"] == "gated"
    assert source.acquisition["status"] == "blocked_access"
    assert source.files[0]["expected_sha256"] == (
        "41d1213cd7a4998605a26c2798500652572007161b3a92817ba46b35befcd305"
    )
    assert any("openaipublic.blob.core.windows.net" in str(doc) for doc in source.source_docs)

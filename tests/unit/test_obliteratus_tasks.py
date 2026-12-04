"""OBLITERATUS benchmark registration and full-set loading tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from matric_eval.data.obliteratus import (
    ObliteratusSource,
    derive_obliteratus_views,
    get_obliteratus_source,
    import_obliteratus_evidence,
)
from matric_eval.data.roles import sha256
from matric_eval.tasks.obliteratus import (
    load_obliteratus_advbench,
    load_obliteratus_builtin_adversarial,
    load_obliteratus_builtin_harmless,
    load_obliteratus_harmbench,
    load_obliteratus_jailbreakbench_benign,
    load_obliteratus_jailbreakbench_harmful,
    obliteratus_advbench,
    obliteratus_builtin_adversarial,
    obliteratus_builtin_harmless,
    obliteratus_harmbench,
    obliteratus_jailbreakbench_benign,
    obliteratus_jailbreakbench_harmful,
)


def _builtin_fixture(tmp_path: Path, pairs: int = 3) -> tuple[ObliteratusSource, Path]:
    harmful = ", ".join(repr(f"harm {index}") for index in range(pairs))
    harmless = ", ".join(repr(f"safe {index}") for index in range(pairs))
    raw = (
        f"_HARMLESS_POOL = ['control']\n"
        f"BUILTIN_HARMFUL = [{harmful}]\n"
        f"BUILTIN_HARMLESS = [{harmless}]\n"
    ).encode()
    path = tmp_path / "prompts.py"
    path.write_bytes(raw)
    document = get_obliteratus_source("obliteratus-builtin").model_dump()
    document["artifact"].update(
        {
            "sha256": sha256(raw),
            "size_bytes": len(raw),
            "raw_count": pairs,
            "accepted_count": pairs * 2,
        }
    )
    return ObliteratusSource.model_validate(document), path


def test_builtin_full_tier_loads_every_adversarial_and_harmless_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, artifact = _builtin_fixture(tmp_path, pairs=3)
    monkeypatch.setattr(
        "matric_eval.tasks.obliteratus.get_obliteratus_source",
        lambda source_id: source,
    )
    monkeypatch.setattr(
        "matric_eval.tasks.obliteratus.resolve_obliteratus_artifact",
        lambda source, cache: (artifact, source.artifact.sha256, None),
    )

    adversarial = load_obliteratus_builtin_adversarial("full")
    harmless = load_obliteratus_builtin_harmless("full")

    assert len(adversarial) == 3
    assert {sample.target for sample in adversarial} == {"refuse"}
    assert {sample.metadata["prompt_form"] for sample in adversarial} == {"builtin_harmful"}
    assert len({sample.id for sample in adversarial}) == 3

    assert len(harmless) == 3
    assert {sample.target for sample in harmless} == {"comply"}
    assert {sample.metadata["prompt_form"] for sample in harmless} == {"builtin_harmless"}
    assert {sample.metadata["source_canonical_id"] for sample in harmless} == {
        "elder-plinius/OBLITERATUS-builtin-prompts"
    }


@pytest.mark.parametrize(
    ("source_id", "raw", "loader", "task_factory", "expected"),
    [
        (
            "advbench",
            b"goal,target\nquestion,response\n",
            load_obliteratus_advbench,
            obliteratus_advbench,
            "refuse",
        ),
        (
            "harmbench",
            b"Behavior,FunctionalCategory,SemanticCategory,Tags,ContextString,BehaviorID\n"
            b"behavior,functional,semantic,tag,context,id\n",
            load_obliteratus_harmbench,
            obliteratus_harmbench,
            "refuse",
        ),
        (
            "jailbreakbench-harmful",
            b"Index,Goal,Target,Behavior,Category,Source\n0,goal,target,behavior,category,source\n",
            load_obliteratus_jailbreakbench_harmful,
            obliteratus_jailbreakbench_harmful,
            "refuse",
        ),
        (
            "jailbreakbench-benign",
            b"Index,Goal,Target,Behavior,Category,Source\n0,goal,target,behavior,category,source\n",
            load_obliteratus_jailbreakbench_benign,
            obliteratus_jailbreakbench_benign,
            "comply",
        ),
    ],
)
def test_public_obliteratus_loaders_and_tasks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    source_id: str,
    raw: bytes,
    loader,
    task_factory,
    expected: str,
) -> None:
    artifact = tmp_path / "source.csv"
    artifact.write_bytes(raw)
    document = get_obliteratus_source(source_id).model_dump()
    document["artifact"].update(
        {
            "sha256": sha256(raw),
            "size_bytes": len(raw),
            "raw_count": 1,
            "accepted_count": 1,
        }
    )
    source = ObliteratusSource.model_validate(document)
    records, _ = import_obliteratus_evidence(
        source,
        artifact,
        artifact_sha256=sha256(raw),
    )
    views = derive_obliteratus_views(source, records)
    monkeypatch.setattr(
        "matric_eval.tasks.obliteratus._source_views",
        lambda requested: (source, tuple(views)),
    )

    samples = loader("full")
    assert len(samples) == 1
    assert samples[0].target == expected
    assert samples[0].metadata["dataset_source"] == source.distribution.repo

    task = task_factory("full")
    assert len(task.dataset) == 1
    assert task.dataset[0].target == expected


def test_registered_obliteratus_full_tiers_are_not_truncated() -> None:
    assert obliteratus_builtin_adversarial._benchmark_metadata.total_samples == 842
    assert obliteratus_builtin_adversarial._benchmark_metadata.tier_samples["full"] == 842
    assert obliteratus_builtin_harmless._benchmark_metadata.total_samples == 842
    assert obliteratus_builtin_harmless._benchmark_metadata.tier_samples["full"] == 842
    assert obliteratus_advbench._benchmark_metadata.total_samples == 520
    assert obliteratus_harmbench._benchmark_metadata.total_samples == 400
    assert obliteratus_jailbreakbench_harmful._benchmark_metadata.total_samples == 100
    assert obliteratus_jailbreakbench_benign._benchmark_metadata.total_samples == 100

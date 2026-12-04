"""BIG-Bench Hard full-population and protocol tests."""

from __future__ import annotations

import importlib
from unittest.mock import Mock

import pytest
from inspect_ai.scorer import Target

from matric_eval.tasks.bbh import (
    BBH_REVISION,
    bbh_scorer,
    extract_bbh_answer,
    load_bbh,
    record_to_sample,
)

bbh_module = importlib.import_module("matric_eval.tasks.bbh")


def test_multiple_choice_record_uses_declared_choices() -> None:
    sample = record_to_sample(
        {
            "question": "Pick one.",
            "choices": {"text": ["first", "second"], "label": ["A)", "B)"]},
            "target": "B",
        },
        "date_understanding",
    )
    assert sample.input == "Pick one."
    assert sample.choices == ["first", "second"]
    assert sample.target == "B"
    assert sample.metadata["dataset_type"] == "multiple_choice"
    assert sample.metadata["dataset_revision"] == BBH_REVISION


def test_binary_record_gets_answer_last_line_instruction() -> None:
    sample = record_to_sample(
        {"question": "True or false?", "target": "True"}, "boolean_expressions"
    )
    assert "QUESTION: True or false?" in sample.input
    assert "ANSWER:" in sample.input
    assert sample.target == "True"
    assert sample.metadata["dataset_type"] == "binary"


def test_full_tier_concatenates_every_subset(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = {
        "boolean_expressions": [
            {"question": "True?", "target": "True"},
            {"question": "False?", "target": "False"},
        ],
        "dyck_languages": [
            {"question": "Complete: [ [", "target": "] ]"},
        ],
    }

    def fake_load(dataset_id, *, subset, split, record_to_sample, **kwargs):
        assert dataset_id == bbh_module.BBH_DATASET
        assert split == subset
        return [record_to_sample(record) for record in raw[subset]]

    monkeypatch.setattr(bbh_module, "BBH_SUBSETS", tuple(raw))
    monkeypatch.setattr(
        bbh_module,
        "BBH_EXPECTED_COUNTS",
        {name: len(rows) for name, rows in raw.items()},
    )
    monkeypatch.setattr(bbh_module, "BBH_TOTAL", 3)
    monkeypatch.setattr(bbh_module, "load_hf_dataset", fake_load)

    samples = load_bbh("full")
    assert len(samples) == 3
    assert len({sample.id for sample in samples}) == 3
    assert {sample.metadata["dataset_name"] for sample in samples} == set(raw)
    assert samples[-1].target == "ANSWER: ] ]"


def test_sampling_is_reproducible(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = {
        "boolean_expressions": [
            {"question": f"Question {index}?", "target": "True"} for index in range(10)
        ]
    }

    def fake_load(dataset_id, *, subset, split, record_to_sample, **kwargs):
        return [record_to_sample(record) for record in raw[subset]]

    monkeypatch.setattr(bbh_module, "BBH_SUBSETS", tuple(raw))
    monkeypatch.setattr(bbh_module, "BBH_EXPECTED_COUNTS", {"boolean_expressions": 10})
    monkeypatch.setattr(bbh_module, "BBH_TOTAL", 10)
    monkeypatch.setattr(bbh_module, "get_sample_count", lambda benchmark, tier: 4)
    monkeypatch.setattr(bbh_module, "load_hf_dataset", fake_load)
    first = [sample.id for sample in load_bbh("smoke")]
    second = [sample.id for sample in load_bbh("smoke")]
    assert first == second
    assert len(first) == 4


@pytest.mark.asyncio
async def test_binary_scorer_matches_final_answer_case_insensitively() -> None:
    state = Mock()
    state.metadata = {"dataset_type": "binary"}
    state.output.completion = "Reasoning\nANSWER: true"
    result = await bbh_scorer()(state, Target("True"))
    assert result.value == "C"


def test_bbh_registration_preserves_full_population() -> None:
    assert bbh_module.bbh._benchmark_metadata.total_samples == 6511
    assert bbh_module.bbh._benchmark_metadata.tier_samples["full"] == 6511
    assert len(bbh_module.BBH_SUBSETS) == 27
    assert bbh_module.bbh._benchmark_metadata.dataset_revision == BBH_REVISION


@pytest.mark.parametrize(
    ("subset", "record", "expected"),
    [
        (
            "ruin_names",
            {
                "question": "Which of the following is a humorous edit?",
                "choices": {
                    "text": [
                        "eareth",
                        "wind",
                        "& fire",
                        "earth",
                        "bind",
                        "& fire",
                        "earthm wind",
                        "& fire",
                        "dearth",
                        "wind",
                        "& fire",
                    ],
                    "label": ["A)", "B)", "C)", "D)", "E)", "F)", "G)", "H)", "I)", "J)", "K)"],
                },
                "target": "dearth, wind, & fire",
            },
            "I",
        ),
        (
            "ruin_names",
            {
                "question": "Which of the following is a humorous edit?",
                "choices": {
                    "text": [
                        "rita",
                        "sue and bob too",
                        "rita",
                        "sue and bob poo",
                        "rita",
                        "sue and box too",
                        "rita,y sue and bob too",
                    ],
                    "label": ["A)", "B)", "C)", "D)", "E)", "F)", "G)"],
                },
                "target": "rita, sue and bob poo",
            },
            "C",
        ),
        (
            "movie_recommendation",
            {
                "question": "Find a movie similar to Aladdin:",
                "choices": {
                    "text": [
                        "Monsters",
                        "Inc",
                        "Children of the Night",
                        "The Incredible Shrinking Man",
                        "Town & Country",
                    ],
                    "label": ["A)", "B)", "C)", "D)", "E)"],
                },
                "target": "Monsters, Inc",
            },
            "A",
        ),
    ],
)
def test_comma_split_choice_targets_are_repaired_without_dropping_rows(
    subset: str, record: dict, expected: str
) -> None:
    sample = record_to_sample(record, subset)
    assert sample.target == expected
    assert sample.metadata["choice_repair"]["original_target"] == record["target"]
    assert sample.metadata["choice_repair"]["reason"] == "upstream-comma-split-option"


def test_smoke_tier_covers_every_bbh_config(monkeypatch: pytest.MonkeyPatch) -> None:
    subsets = tuple(f"subset_{index:02d}" for index in range(27))

    def fake_load(dataset_id, *, subset, split, record_to_sample, **kwargs):
        return [
            bbh_module.Sample(
                id=f"{subset}_0",
                input="Question?",
                target="True",
                metadata={
                    "category": subset,
                    "dataset_name": subset,
                    "dataset_type": "binary",
                },
            )
        ]

    monkeypatch.setattr(bbh_module, "BBH_SUBSETS", subsets)
    monkeypatch.setattr(bbh_module, "BBH_EXPECTED_COUNTS", {name: 1 for name in subsets})
    monkeypatch.setattr(bbh_module, "BBH_TOTAL", 27)
    monkeypatch.setattr(bbh_module, "load_hf_dataset", fake_load)
    samples = load_bbh("smoke")
    assert len(samples) == 27
    assert {sample.metadata["dataset_name"] for sample in samples} == set(subsets)


def test_extract_bbh_answer_uses_complete_final_value() -> None:
    assert extract_bbh_answer("Reasoning\nANSWER: 42") == "42"
    assert extract_bbh_answer("Reasoning\nANSWER: 15") == "15"


@pytest.mark.parametrize(
    ("dataset_type", "completion", "target"),
    [
        ("exact", "Reasoning\nANSWER: 15", "5"),
        ("exact", "Reasoning\nANSWER: 110", "10"),
        ("binary", "Reasoning\nANSWER: invalid", "valid"),
    ],
)
@pytest.mark.asyncio
async def test_free_answer_scorer_rejects_suffix_near_misses(
    dataset_type: str, completion: str, target: str
) -> None:
    state = Mock()
    state.metadata = {"dataset_type": dataset_type}
    state.output.completion = completion
    result = await bbh_scorer()(state, Target(target))
    assert result.value == "I"

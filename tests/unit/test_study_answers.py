"""Regression coverage for reasoning/answer boundaries in sealed observations."""

from __future__ import annotations

import copy
import hashlib

import pytest

from matric_eval.studies.answers import extract_study_answer


@pytest.mark.parametrize(
    ("completion", "answer", "status"),
    [
        ("Hidden reasoning</think>\nFinal answer", "\nFinal answer", "complete"),
        ("<think>Hidden reasoning</think>Final answer", "Final answer", "complete"),
        ("The answer is (A), but I should check it", "", "missing-delimiter"),
        ("Hidden reasoning</think>  ", "  ", "empty-final"),
        (
            "Hidden</think>Quote the literal </think> tag",
            "Quote the literal </think> tag",
            "complete",
        ),
    ],
)
def test_raw_thinking_boundary(completion: str, answer: str, status: str) -> None:
    observation = {"completion": completion, "runtime": {"engine": "vllm"}}
    original = copy.deepcopy(observation)

    actual, metadata = extract_study_answer(observation, reasoning_mode="on")

    assert actual == answer
    assert metadata["status"] == status
    assert metadata["policy"] == "raw-vllm-thinking-final-v1"
    assert metadata["answer_sha256"] == hashlib.sha256(answer.encode()).hexdigest()
    assert metadata["answer_characters"] + metadata["removed_characters"] == len(completion)
    assert observation == original
    assert "Hidden" not in str(metadata)


@pytest.mark.parametrize(
    ("runtime", "reasoning_mode"),
    [(None, "on"), ({"engine": "openai"}, "on"), ({"engine": "vllm"}, "off")],
)
def test_final_content_is_not_reinterpreted(runtime: dict | None, reasoning_mode: str) -> None:
    completion = "Quote the literal </think> delimiter."
    answer, metadata = extract_study_answer(
        {"completion": completion, "runtime": runtime}, reasoning_mode=reasoning_mode
    )
    assert answer == completion
    assert metadata["policy"] == "completion-as-answer-v1"
    assert metadata["removed_characters"] == 0


def test_invalid_completion_is_rejected() -> None:
    with pytest.raises(ValueError, match="completion must be a string"):
        extract_study_answer({"completion": None}, reasoning_mode="on")

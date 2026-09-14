"""Answer views for sealed study observations; raw evidence remains unchanged."""

from __future__ import annotations

import hashlib
from typing import Any, Mapping


def extract_study_answer(
    observation: Mapping[str, Any], *, reasoning_mode: str
) -> tuple[str, dict[str, Any]]:
    """Separate raw vLLM thinking output from its final answer.

    The qualified thinking template opens the reasoning block in the prompt,
    so generated text normally has only the closing delimiter. Without that
    delimiter, a raw thinking completion has not reached an answer, including
    when it contains a plausible answer or code inside unfinished reasoning.
    Already separated provider content and non-thinking output pass through.
    """
    completion = observation.get("completion")
    if not isinstance(completion, str):
        raise ValueError("observation completion must be a string")
    runtime = observation.get("runtime")
    raw_thinking = (
        reasoning_mode == "on" and isinstance(runtime, dict) and runtime.get("engine") == "vllm"
    )
    answer = completion
    removed = 0
    status = "passthrough"
    policy = "completion-as-answer-v1"
    if raw_thinking:
        policy = "raw-vllm-thinking-final-v1"
        reasoning, delimiter, answer = completion.partition("</think>")
        if delimiter:
            removed = len(reasoning) + len(delimiter)
            status = "complete" if answer.strip() else "empty-final"
        else:
            answer = ""
            removed = len(completion)
            status = "missing-delimiter"
    return answer, {
        "policy": policy,
        "status": status,
        "removed_characters": removed,
        "answer_characters": len(answer),
        "answer_sha256": hashlib.sha256(answer.encode("utf-8")).hexdigest(),
    }

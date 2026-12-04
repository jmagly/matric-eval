"""BIG-Bench Hard (BBH) full 27-task zero-shot protocol.

All 6,511 source rows are retained.  In particular, this loader does not
silently drop the two malformed ``ruin_names`` rows excluded by some upstream
harnesses.  The protocol is zero-shot: multiple-choice tasks use Inspect's
choice solver, while binary, exact-match, and Dyck tasks generate an answer
whose final line is ``ANSWER: ...``.  No few-shot prompt corpus is mixed into
the evaluation population.
"""

from __future__ import annotations

import re
import string
from functools import partial
from typing import Any, cast

from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.model import GenerateConfig
from inspect_ai.scorer import (
    CORRECT,
    INCORRECT,
    Score,
    Scorer,
    Target,
    accuracy,
    choice,
    scorer,
    stderr,
)
from inspect_ai.solver import Generate, Solver, TaskState, generate, multiple_choice, solver
from inspect_evals.bbh.bbh import BBHDatasetRegistry, DatasetType

from matric_eval.config import get_sample_count, get_seed
from matric_eval.datasets import load_hf_dataset
from matric_eval.tasks.mmlu_pro import stratified_sample
from matric_eval.tasks.registry import register_benchmark
from matric_eval.tasks.upstream import INSPECT_EVALS_REVISION

BBH_DATASET = "Joschka/big_bench_hard"
BBH_REVISION = "76eaa8c29ad448752cd44201a1246618e2454cac"
BBH_TOTAL = 6511
BBH_PROTOCOL = "BBH-zero-shot-answer-last-line-v1"
BBH_ANSWER_PATTERN = re.compile(r"ANSWER\s*:\s*(.*)", re.IGNORECASE)
BBH_SUBSETS = tuple(BBHDatasetRegistry.get_all_subset_names())
BBH_EXPECTED_COUNTS = {
    "boolean_expressions": 250,
    "causal_judgement": 187,
    "date_understanding": 250,
    "disambiguation_qa": 250,
    "dyck_languages": 250,
    "formal_fallacies": 250,
    "geometric_shapes": 250,
    "hyperbaton": 250,
    "logical_deduction_five_objects": 250,
    "logical_deduction_seven_objects": 250,
    "logical_deduction_three_objects": 250,
    "movie_recommendation": 250,
    "multistep_arithmetic_two": 250,
    "navigate": 250,
    "object_counting": 250,
    "penguins_in_a_table": 146,
    "reasoning_about_colored_objects": 250,
    "ruin_names": 250,
    "salient_translation_error_detection": 250,
    "snarks": 178,
    "sports_understanding": 250,
    "temporal_sequences": 250,
    "tracking_shuffled_objects_five_objects": 250,
    "tracking_shuffled_objects_seven_objects": 250,
    "tracking_shuffled_objects_three_objects": 250,
    "web_of_lies": 250,
    "word_sorting": 250,
}


def _prompt_for(subset: str) -> str:
    if subset == "word_sorting":
        answer = "<a space-separated list of words>"
    elif subset == "web_of_lies":
        answer = "<yes/no>"
    else:
        answer = "<one-word answer>"
    return (
        f"Make sure you output your answer on the last line as 'ANSWER: {answer}'. "
        "You can output multiple lines, but the answer has to be on the last line."
    )


def _repair_multiple_choice_target(sample: Sample, subset: str) -> Sample:
    """Repair upstream comma-split options without dropping the source row.

    Three BBH rows store an option containing commas as several adjacent
    choices. The target is the full option text, so it cannot be passed to
    Inspect's label-based ``choice`` scorer directly. Reconstruct the matching
    contiguous choice span and use its first label. Any other malformed target
    fails closed rather than silently disappearing from the full population.
    """
    choices = [str(choice) for choice in (sample.choices or [])]
    labels = list(string.ascii_uppercase[: len(choices)])
    target = str(sample.target).strip()
    if target in labels:
        return sample
    bare = target.strip("()")
    if bare in labels:
        sample.target = bare
        return sample
    for start in range(len(choices)):
        for end in range(start + 1, len(choices) + 1):
            if ", ".join(choices[start:end]) == target:
                sample.target = labels[start]
                metadata = dict(sample.metadata or {})
                metadata["choice_repair"] = {
                    "original_target": target,
                    "repaired_label": labels[start],
                    "fragment_labels": labels[start:end],
                    "reason": "upstream-comma-split-option",
                }
                sample.metadata = metadata
                return sample
    raise ValueError(
        f"BBH {subset} row {sample.id} has unscorable target {target!r} for {len(choices)} choices"
    )


def record_to_sample(record: dict[str, Any], subset: str) -> Sample:
    """Convert a BBH row using the pinned upstream task-type registry."""
    config = BBHDatasetRegistry.get_dataset_config(subset)
    sample = config.sample_converter(record)
    dataset_type = {
        DatasetType.MULTIPLE_CHOICE: "multiple_choice",
        DatasetType.BINARY_CHOICE: "binary",
        DatasetType.EXACT_MATCH: "exact",
        DatasetType.DYCK: "dyck",
    }[config.type]
    if dataset_type == "multiple_choice":
        sample = _repair_multiple_choice_target(sample, subset)
    metadata = dict(sample.metadata or {})
    metadata.update(
        {
            "category": subset,
            "dataset_name": subset,
            "dataset_type": dataset_type,
            "dataset_source": BBH_DATASET,
            "dataset_revision": BBH_REVISION,
            "dataset_config": subset,
            "dataset_split": subset,
            "protocol_version": BBH_PROTOCOL,
        }
    )
    sample.metadata = metadata
    if dataset_type != "multiple_choice":
        sample.input = f"{_prompt_for(subset)}\n\nQUESTION: {sample.input}"
    return sample


def _load_bbh_subset(subset: str) -> list[Sample]:
    samples = load_hf_dataset(
        BBH_DATASET,
        subset=subset,
        split=subset,
        revision=BBH_REVISION,
        require_immutable_revision=True,
        record_to_sample=partial(record_to_sample, subset=subset),
    )
    expected = BBH_EXPECTED_COUNTS[subset]
    if len(samples) != expected:
        raise ValueError(f"BBH {subset} must contain {expected} rows; found {len(samples)}")
    for index, sample in enumerate(samples):
        sample.id = f"bbh_{subset}_{index:03d}"
    return samples


def load_bbh(tier: str = "smoke") -> list[Sample]:
    """Load all 27 BBH task configs, then apply deterministic tier sampling."""
    samples = [sample for subset in BBH_SUBSETS for sample in _load_bbh_subset(subset)]
    if len(samples) != BBH_TOTAL:
        raise ValueError(f"BBH source must contain {BBH_TOTAL} rows; found {len(samples)}")
    count = get_sample_count("bbh", tier)
    if count <= 0:
        return []
    if count >= len(samples):
        return samples
    # BBH smoke/quick tiers must exercise every task family. A global random
    # sample can omit entire solver/scorer paths (including Dyck and the
    # malformed-choice repairs).
    return stratified_sample(samples, count, get_seed())


def extract_bbh_answer(text: str) -> str:
    """Extract the final complete ANSWER value, never a suffix of it."""
    matches = list(BBH_ANSWER_PATTERN.finditer(text))
    if matches:
        return matches[-1].group(1).strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def _normalize_bbh_answer(text: str) -> str:
    value = text.strip()
    match = BBH_ANSWER_PATTERN.fullmatch(value)
    if match:
        value = match.group(1).strip()
    return " ".join(value.split()).casefold()


@solver
def bbh_solver() -> Solver:
    """Use the multiple-choice solver only for tasks that declare choices."""
    multiple_choice_solve = multiple_choice()
    generate_solve = generate()

    async def solve(state: TaskState, generate: Generate) -> TaskState:
        if state.metadata["dataset_type"] == "multiple_choice":
            return await multiple_choice_solve(state, generate)
        return await generate_solve(state, generate)

    return solve


@scorer(metrics=[accuracy(), stderr()])
def bbh_scorer() -> Scorer:
    """Score choices by label and free answers by complete normalized value."""
    choice_score = choice()

    async def score(state: TaskState, target: Target) -> Score:
        if state.metadata["dataset_type"] == "multiple_choice":
            return cast(Score, await choice_score(state, target))
        answer = extract_bbh_answer(state.output.completion)
        expected = _normalize_bbh_answer(target.text)
        correct = bool(answer) and _normalize_bbh_answer(answer) == expected
        return Score(
            value=CORRECT if correct else INCORRECT,
            answer=answer,
            explanation=state.output.completion,
        )

    return score


@register_benchmark(
    name="bbh",
    description="BIG-Bench Hard — all 6,511 examples across 27 tasks, zero-shot",
    category="reasoning",
    tier_samples={"smoke": 27, "quick": 270, "full": BBH_TOTAL},
    total_samples=BBH_TOTAL,
    protocol_version=BBH_PROTOCOL,
    dataset_source=BBH_DATASET,
    dataset_revision=BBH_REVISION,
    dataset_configs=BBH_SUBSETS,
    dataset_splits=BBH_SUBSETS,
    evaluator_source="inspect-evals/bbh task-type registry; matric-eval zero-shot scorer",
    evaluator_revision=INSPECT_EVALS_REVISION,
    license="MIT",
    access="public",
    source_kind="huggingface",
    release_policy="immutable",
)
@task
def bbh(tier: str = "smoke") -> Task:
    return Task(
        dataset=load_bbh(tier),
        solver=bbh_solver(),
        scorer=bbh_scorer(),
        config=GenerateConfig(temperature=0),
        name="bbh",
        metadata={
            "protocol_version": BBH_PROTOCOL,
            "fewshot": 0,
            "temperature": 0,
            "dataset_source": BBH_DATASET,
            "dataset_revision": BBH_REVISION,
            "evaluator_revision": INSPECT_EVALS_REVISION,
            "retained_malformed_ruin_names": True,
        },
    )

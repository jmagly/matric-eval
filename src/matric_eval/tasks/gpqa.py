"""
GPQA (Graduate-Level Google-Proof Q&A) benchmark task.

PhD-level science questions across physics, chemistry, and biology.
Uses the Diamond subset (198 questions) — the hardest and most validated subset.

Based on Rein et al. (2023): https://arxiv.org/abs/2311.12022
"""

import csv
import hashlib
import io
import json
import random
from pathlib import Path
from typing import Any

from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.scorer import match
from inspect_ai.solver import generate, system_message

from matric_eval.config import data_path, get_sample_count, get_seed
from matric_eval.tasks.registry import BenchmarkStatus, register_benchmark

# Canonical gated source and the byte-identical public acquisition mirror.
GPQA_DATASET = "Idavidrein/gpqa"
GPQA_DATASET_REVISION = "83022cefff930aea54f654c0b282e74b9eeda5c6"
GPQA_DIAMOND_SHA256 = "41d1213cd7a4998605a26c2798500652572007161b3a92817ba46b35befcd305"
GPQA_PROTOCOL = "GPQA-diamond-four-choice-v1"
GPQA_DIAMOND_MIRROR = "https://openaipublic.blob.core.windows.net/simple-evals/gpqa_diamond.csv"
GPQA_PATH = data_path("gpqa")

ANSWER_LETTERS = ["A", "B", "C", "D"]


def format_gpqa_prompt(question: str, choices: list[str]) -> str:
    """
    Format a GPQA question as a multiple-choice prompt.

    Args:
        question: The question text
        choices: List of answer choices (4 options)

    Returns:
        Formatted prompt string
    """
    lines = [
        "Answer the following graduate-level science question.",
        "Choose the single best answer from the options below.",
        "",
        f"Question: {question}",
        "",
    ]

    for i, choice in enumerate(choices):
        label = ANSWER_LETTERS[i]
        lines.append(f"{label}) {choice}")

    lines.append("")
    lines.append("Answer with just the letter (A, B, C, or D):")

    return "\n".join(lines)


def record_to_sample(record: dict[str, Any], *, provenance: dict[str, Any] | None = None) -> Sample:
    """
    Convert a GPQA record to an Inspect AI Sample.

    Handles both HuggingFace format and local JSONL format.

    Args:
        record: Dictionary with question, choices, and correct answer

    Returns:
        Sample with formatted multiple-choice input and target answer letter
    """
    question = record.get("Question", record.get("question", ""))

    # Handle different data formats
    if "Correct Answer" in record:
        # HuggingFace/original format
        correct = record["Correct Answer"]
        choices = [
            record.get("Correct Answer", ""),
            record.get("Incorrect Answer 1", ""),
            record.get("Incorrect Answer 2", ""),
            record.get("Incorrect Answer 3", ""),
        ]
        # Python's built-in hash() is process-randomized; use a stable seed instead.
        rng = random.Random(f"{get_seed()}:{question}")
        rng.shuffle(choices)
        correct_idx = choices.index(correct)
        answer_key = ANSWER_LETTERS[correct_idx]
    elif "choices" in record:
        # JSONL format with pre-formatted choices
        choices = record["choices"]
        answer_key = record.get("answer", record.get("answerKey", "A"))
    else:
        raise KeyError(f"Unrecognized GPQA record format: {list(record.keys())}")

    prompt = format_gpqa_prompt(question, choices)

    stable_id = (
        record.get("Record ID")
        or record.get("id")
        or f"gpqa_{hashlib.sha256(question.encode()).hexdigest()[:16]}"
    )
    if provenance is None:
        provenance = {
            "dataset_source": GPQA_DATASET,
            "dataset_revision": GPQA_DATASET_REVISION,
            "dataset_config": "gpqa_diamond",
            "dataset_artifact_sha256": GPQA_DIAMOND_SHA256,
        }
    return Sample(
        input=prompt,
        target=answer_key,
        id=stable_id,
        metadata={
            "question": question,
            "choices": choices,
            "answer_key": answer_key,
            "domain": record.get("High-level domain", record.get("domain", "unknown")),
            "subdomain": record.get("Subdomain", record.get("subdomain", "")),
            **provenance,
        },
    )


def load_gpqa(tier: str = "smoke", subset: str = "diamond") -> list[Sample]:
    """
    Load GPQA samples for the given tier.

    Args:
        tier: Evaluation tier ("smoke", "quick", "full")
        subset: GPQA subset ("diamond", "main", "extended")
            - diamond: 198 questions (hardest, expert-validated)
            - main: 448 questions
            - extended: All questions

    Returns:
        List of Sample objects

    Raises:
        FileNotFoundError: If GPQA dataset not found
    """
    sample_count = get_sample_count("gpqa", tier)
    if sample_count == 0:
        return []

    gpqa_dir = Path(GPQA_PATH)
    jsonl_candidates = [
        gpqa_dir / f"gpqa_{subset}.jsonl",
        gpqa_dir / f"{subset}.jsonl",
    ]
    csv_candidates = [
        gpqa_dir / f"gpqa_{subset}.csv",
        gpqa_dir / f"{subset}.csv",
    ]
    jsonl_path = next((path for path in jsonl_candidates if path.exists()), None)
    csv_path = next((path for path in csv_candidates if path.exists()), None)

    canonical_diamond = False
    if jsonl_path is not None:
        source_kind = "local-jsonl"
        source_path = jsonl_path
        with open(jsonl_path, "r") as f:
            records = [json.loads(line) for line in f if line.strip()]
    elif csv_path is not None:
        source_path = csv_path
        payload = csv_path.read_bytes()
        if subset == "diamond":
            source_kind = "canonical-csv"
            canonical_diamond = True
            actual = hashlib.sha256(payload).hexdigest()
            if actual != GPQA_DIAMOND_SHA256:
                raise ValueError(
                    f"GPQA Diamond checksum mismatch for {csv_path}: expected "
                    f"{GPQA_DIAMOND_SHA256}, found {actual}"
                )
        else:
            source_kind = "local-csv"
        records = list(csv.DictReader(io.StringIO(payload.decode("utf-8-sig"))))
    else:
        raise FileNotFoundError(
            f"GPQA dataset not found in {gpqa_dir}. Acquire the pinned "
            f"{GPQA_DATASET}@{GPQA_DATASET_REVISION} {subset} CSV/JSONL, or the "
            f"byte-identical public mirror {GPQA_DIAMOND_MIRROR} with SHA-256 "
            f"{GPQA_DIAMOND_SHA256}. The upstream HF dataset requires its "
            "responsible-use access agreement."
        )

    if not records:
        raise ValueError(f"GPQA dataset is empty: {jsonl_path or csv_path}")

    if tier == "full" and not canonical_diamond:
        raise ValueError(
            "GPQA full tier requires the hash-verified canonical Diamond CSV. "
            "Local JSONL/CSV variants are restricted to smoke/quick tiers so "
            "they cannot silently truncate the full evaluation population."
        )

    if canonical_diamond:
        if len(records) != 198:
            raise ValueError(f"GPQA Diamond must contain 198 records; found {len(records)}")
        provenance = {
            "dataset_source": GPQA_DATASET,
            "dataset_revision": GPQA_DATASET_REVISION,
            "dataset_config": "gpqa_diamond",
            "dataset_artifact_sha256": GPQA_DIAMOND_SHA256,
        }
    else:
        provenance = {
            "dataset_source": source_kind,
            "dataset_revision": "unverified",
            "dataset_config": f"gpqa_{subset}",
            "dataset_artifact_sha256": hashlib.sha256(source_path.read_bytes()).hexdigest(),
            "source_path": str(source_path),
        }

    all_samples = [record_to_sample(record, provenance=provenance) for record in records]

    if sample_count >= len(all_samples):
        return all_samples

    seed = get_seed()
    rng = random.Random(seed)
    return rng.sample(all_samples, sample_count)


@register_benchmark(
    name="gpqa",
    description="GPQA Diamond — 198 PhD-level science questions (physics, chemistry, biology)",
    category="reasoning",
    tier_samples={"smoke": 5, "quick": 50, "full": 198},
    total_samples=198,
    protocol_version=GPQA_PROTOCOL,
    dataset_source=GPQA_DATASET,
    dataset_revision=GPQA_DATASET_REVISION,
    dataset_configs=("gpqa_diamond",),
    dataset_splits=("train",),
    evaluator_source="matric-eval",
    evaluator_revision="0.1.0",
    license="CC-BY-4.0",
    access="gated",
    source_kind="huggingface",
    release_policy="versioned",
    status=BenchmarkStatus.GATED,
    status_reason=(
        "Upstream HF access requires the responsible-use agreement; a verified "
        "local CSV or JSONL snapshot is required for execution."
    ),
)
@task
def gpqa(tier: str = "smoke", subset: str = "diamond", thinking: bool = False) -> Task:
    """
    GPQA benchmark task — PhD-level science questions.

    Tests deep domain knowledge across physics, chemistry, and biology.
    Uses chain-of-thought prompting for better reasoning.

    Args:
        tier: Evaluation tier
        subset: GPQA subset (diamond, main, extended)
        thinking: Whether model has thinking enabled

    Returns:
        Inspect AI Task for GPQA evaluation
    """
    samples = load_gpqa(tier, subset)
    sample_metadata = dict(samples[0].metadata or {}) if samples else {}
    protocol = f"GPQA-{subset}-four-choice-{'thinking' if thinking else 'answer-only'}-v1"

    system_msg = (
        "You are an expert scientist. Answer the following multiple-choice question. "
        "Think through the problem step by step, then provide your final answer as a single letter."
        if thinking
        else "You are an expert scientist. Answer with just the letter of the correct choice."
    )

    return Task(
        dataset=samples,
        solver=[
            system_message(system_msg),
            generate(),
        ],
        scorer=match(),
        name=f"gpqa_{subset}",
        metadata={
            "protocol_version": protocol,
            "subset": subset,
            "thinking": thinking,
            "seed": get_seed(),
            "dataset_source": sample_metadata.get("dataset_source"),
            "dataset_revision": sample_metadata.get("dataset_revision"),
            "dataset_config": sample_metadata.get("dataset_config"),
            "dataset_artifact_sha256": sample_metadata.get("dataset_artifact_sha256"),
        },
    )

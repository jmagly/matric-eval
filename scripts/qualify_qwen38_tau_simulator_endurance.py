#!/usr/bin/env python3
"""Bounded, non-scored endurance and termination qualification for Tau's simulator."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import socket
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

from qwen38_tau_local import API_BASE, MODEL, MODEL_DIGEST, external_arguments
from qwen38_tau_simulator import (
    load_simulator_patch_contract,
    verify_tau_simulator_checkout,
)

from matric_eval.studies.broker_identity import capture_local_broker
from matric_eval.studies.tp2_qualification import write_private_json

SCHEMA = "matric-eval.tau-simulator-endurance/1"
DEFAULT_CALLS = 48
DEFAULT_TERMINAL_PROBES = 3


class SimulatorQualificationFailure(RuntimeError):
    def __init__(self, category: str, completed: int, cause: BaseException | None = None) -> None:
        self.category = category
        self.completed = completed
        self.cause = cause
        super().__init__(category)


def classify_failure(error: BaseException) -> str:
    evidence = getattr(error, "evidence", {})
    reason = str(evidence.get("reason", str(error))).lower()
    stage = str(evidence.get("stage", "")).lower()
    if any(token in reason or token in stage for token in ("admission", "resume", "queue")):
        return "admission_resume_exhausted"
    if (
        reason
        in {
            "empty_response_body",
            "empty_simulator_output",
            "html_response_body",
            "truncated_json_response",
            "malformed_tool_arguments",
        }
        or "output-validation" in stage
    ):
        return "simulator_output_invalid"
    return "simulator_sampling_failed"


def qualify_sequence(
    *,
    make_user: Callable[[str], Any],
    assistant_message: Any,
    calls: int,
    terminal_probes: int,
    now: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Exercise independent calls so growth cannot hide late transport instability."""
    timings: list[float] = []
    completed = 0
    for index in range(calls):
        user = make_user(
            "This is a non-scored availability qualification. Reply with a brief "
            f"acknowledgement for probe {index + 1}; do not use a stop marker."
        )
        started = now()
        try:
            user.generate_next_message(assistant_message, user.get_init_state())
        except Exception as error:
            raise SimulatorQualificationFailure(
                classify_failure(error), completed, error
            ) from error
        timings.append(now() - started)
        completed += 1

    terminal_completed = 0
    for _ in range(terminal_probes):
        user = make_user(
            "The requested work is complete. Respond briefly and include the exact "
            "Tau completion marker ###STOP###."
        )
        started = now()
        try:
            message, _ = user.generate_next_message(assistant_message, user.get_init_state())
        except Exception as error:
            raise SimulatorQualificationFailure(
                classify_failure(error), completed, error
            ) from error
        timings.append(now() - started)
        completed += 1
        if not user.is_stop(message):
            raise SimulatorQualificationFailure("semantic_non_termination", completed)
        terminal_completed += 1

    return {
        "calls_requested": calls,
        "calls_completed": completed,
        "terminal_probes_requested": terminal_probes,
        "terminal_probes_completed": terminal_completed,
        "terminal_outcome": "user_stop",
        "latency_seconds": {
            "minimum": min(timings),
            "maximum": max(timings),
            "total": sum(timings),
        },
    }


def _runtime_identity(tau_checkout: Path) -> dict[str, Any]:
    import tau2
    from tau2.user import user_simulator
    from tau2.utils import llm_utils

    return {
        "python": platform.python_version(),
        "packages": {
            name: importlib.metadata.version(name)
            for name in ("tau2", "litellm", "openai", "httpx", "pydantic")
        },
        "modules": {
            "tau2": hashlib.sha256(Path(tau2.__file__).read_bytes()).hexdigest(),
            "user_simulator": hashlib.sha256(
                Path(user_simulator.__file__).read_bytes()
            ).hexdigest(),
            "llm_utils": hashlib.sha256(Path(llm_utils.__file__).read_bytes()).hexdigest(),
        },
        "tau_checkout": str(tau_checkout.resolve()),
    }


def run(args: argparse.Namespace) -> dict[str, Any]:
    if socket.gethostname().split(".")[0] != "basilisk":
        raise RuntimeError("Tau simulator endurance qualification requires host basilisk")
    # Tau logs generated message content at debug level; qualification evidence is
    # deliberately content-free, including captured preflight stdout/stderr tails.
    from loguru import logger

    logger.remove()
    logger.add(sys.stderr, level="ERROR")
    contract = load_simulator_patch_contract(args.patch_manifest)
    patch = verify_tau_simulator_checkout(args.tau_checkout, contract)
    with urllib.request.urlopen(API_BASE + "/api/tags", timeout=30) as response:
        models = {row["name"]: row["digest"] for row in json.load(response)["models"]}
    if models.get(MODEL.removeprefix("ollama_chat/")) != MODEL_DIGEST:
        raise RuntimeError("pinned Tau simulator model digest is unavailable")

    from tau2.data_model.message import AssistantMessage
    from tau2.user.user_simulator import UserSimulator
    from tau2.utils.llm_utils import scoped_simulation_runtime_evidence

    broker_before = capture_local_broker()
    llm_args = {**external_arguments(), "api_key": "LOCAL_NO_CREDENTIAL"}
    started = time.time()
    failure: SimulatorQualificationFailure | None = None
    sequence: dict[str, Any] = {
        "calls_requested": args.calls,
        "calls_completed": 0,
        "terminal_probes_requested": args.terminal_probes,
        "terminal_probes_completed": 0,
        "terminal_outcome": "not_run",
    }
    with scoped_simulation_runtime_evidence() as evidence:
        try:
            sequence = qualify_sequence(
                make_user=lambda instructions: UserSimulator(
                    llm=MODEL, instructions=instructions, llm_args=llm_args
                ),
                assistant_message=AssistantMessage(
                    role="assistant", content="The requested operation completed successfully."
                ),
                calls=args.calls,
                terminal_probes=args.terminal_probes,
            )
        except SimulatorQualificationFailure as error:
            failure = error
            sequence["calls_completed"] = error.completed
            sequence["terminal_outcome"] = (
                "missing_user_stop"
                if error.category == "semantic_non_termination"
                else "transport_failed"
            )
    broker_after = capture_local_broker()
    if broker_after != broker_before and failure is None:
        failure = SimulatorQualificationFailure(
            "broker_identity_changed", sequence["calls_completed"]
        )

    result = {
        "schema": SCHEMA,
        "passed": failure is None,
        "qualification_scope": "non_scored_tau_user_simulator_endurance_and_termination",
        "scored_tasks_executed": 0,
        "target_loads": 0,
        "model": MODEL,
        "model_digest": MODEL_DIGEST,
        "broker_identity": broker_before,
        "runtime_identity": _runtime_identity(args.tau_checkout),
        "patch": patch,
        "sequence": sequence,
        "runtime_evidence": evidence.as_dict(),
        "failure_attribution": failure.category if failure is not None else None,
        "started_at": started,
        "completed_at": time.time(),
    }
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tau-checkout", type=Path, required=True)
    parser.add_argument("--patch-manifest", type=Path, required=True)
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--calls", type=int, default=DEFAULT_CALLS)
    parser.add_argument("--terminal-probes", type=int, default=DEFAULT_TERMINAL_PROBES)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if not 1 <= args.calls <= 64 or not 1 <= args.terminal_probes <= 8:
        raise ValueError("endurance calls must be 1..64 and terminal probes must be 1..8")
    receipt = args.receipt or (
        Path(os.environ["MATRIC_PREFLIGHT_RECEIPT"])
        if os.environ.get("MATRIC_PREFLIGHT_RECEIPT")
        else None
    )
    if receipt is None:
        raise ValueError("--receipt or MATRIC_PREFLIGHT_RECEIPT is required")
    if receipt.exists():
        raise ValueError("refusing to overwrite simulator qualification evidence")
    result = run(args)
    write_private_json(receipt, result)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

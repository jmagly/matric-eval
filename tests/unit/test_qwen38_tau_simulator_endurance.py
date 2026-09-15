"""Deterministic coverage for the live Tau simulator endurance gate."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
SCRIPT = SCRIPTS / "qualify_qwen38_tau_simulator_endurance.py"
SPEC = importlib.util.spec_from_file_location("tau_simulator_endurance", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
endurance = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = endurance
SPEC.loader.exec_module(endurance)


class Failure(RuntimeError):
    def __init__(self, reason: str, stage: str = "simulator-sampling") -> None:
        self.evidence = {"reason": reason, "stage": stage}
        super().__init__(reason)


class User:
    def __init__(self, outcomes: list[object], instructions: str) -> None:
        self.outcomes = outcomes
        self.instructions = instructions

    def get_init_state(self) -> list[object]:
        return []

    def generate_next_message(self, message: object, state: object) -> tuple[object, object]:
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(content=outcome), state

    @staticmethod
    def is_stop(message: object) -> bool:
        return "###STOP###" in message.content


def factory(outcomes: list[object]):
    return lambda instructions: User(outcomes, instructions)


def clock() -> object:
    values = iter(float(value) for value in range(1000))
    return lambda: next(values)


def test_stable_endurance_sequence_requires_terminal_user_stop() -> None:
    outcomes: list[object] = ["ack"] * 48 + ["done ###STOP###"] * 3
    result = endurance.qualify_sequence(
        make_user=factory(outcomes),
        assistant_message=object(),
        calls=48,
        terminal_probes=3,
        now=clock(),
    )
    assert result["calls_completed"] == 51
    assert result["terminal_probes_completed"] == 3
    assert result["terminal_outcome"] == "user_stop"
    assert result["latency_seconds"] == {"minimum": 1.0, "maximum": 1.0, "total": 51.0}


@pytest.mark.parametrize(
    ("outcomes", "category", "completed"),
    [
        (["ack"] * 44 + [Failure("empty_response_body")], "simulator_output_invalid", 44),
        ([Failure("broker_admission_budget_exhausted")], "admission_resume_exhausted", 0),
    ],
)
def test_endurance_attributes_late_output_and_admission_failures(
    outcomes: list[object], category: str, completed: int
) -> None:
    with pytest.raises(endurance.SimulatorQualificationFailure) as caught:
        endurance.qualify_sequence(
            make_user=factory(outcomes),
            assistant_message=object(),
            calls=48,
            terminal_probes=3,
            now=clock(),
        )
    assert caught.value.category == category
    assert caught.value.completed == completed


def test_endurance_rejects_semantic_non_termination() -> None:
    outcomes: list[object] = ["ack"] * 48 + ["thanks without marker"]
    with pytest.raises(endurance.SimulatorQualificationFailure) as caught:
        endurance.qualify_sequence(
            make_user=factory(outcomes),
            assistant_message=object(),
            calls=48,
            terminal_probes=3,
            now=clock(),
        )
    assert caught.value.category == "semantic_non_termination"
    assert caught.value.completed == 49

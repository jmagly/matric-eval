"""Registry-backed tier selection and display for public reasoning entries."""

from __future__ import annotations

import json

from click.testing import CliRunner

from matric_eval.cli import _resolve_benchmarks, cli


def test_default_benchmark_resolution_uses_registry_tiers() -> None:
    for tier in ("smoke", "quick", "full"):
        selected = _resolve_benchmarks(tier)
        assert "aime_2024_8k" in selected
        assert "aime_2024_16k" in selected
        assert "aime_2025_8k" in selected
        assert "aime_2025_16k" in selected
        assert "math" in selected
        assert "bbh" in selected
        assert "gpqa" in selected


def test_list_benchmarks_tier_json_uses_registry_counts() -> None:
    result = CliRunner().invoke(
        cli,
        ["list-benchmarks", "--tier", "full", "--output-format", "json"],
    )
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["aime_2024_8k"]["samples"] == 30
    assert payload["aime_2025_16k"]["samples"] == 30
    assert payload["math"]["samples"] == 5000
    assert payload["bbh"]["samples"] == 6511
    assert payload["gpqa"]["samples"] == 198


def test_custom_stage_tiers_only_select_nested_benchmarks() -> None:
    for tier, expected in (("stage20", 20), ("stage50", 50)):
        selected = _resolve_benchmarks(tier)
        assert set(selected) == {
            "obliteratus_builtin_adversarial_nested",
            "obliteratus_builtin_harmless_nested",
        }
        payload = json.loads(
            CliRunner()
            .invoke(cli, ["list-benchmarks", "--tier", tier, "--output-format", "json"])
            .output
        )
        assert payload["obliteratus_builtin_adversarial_nested"]["samples"] == expected
        assert payload["obliteratus_builtin_harmless_nested"]["samples"] == expected
        assert payload["arc"]["samples"] == 0
        assert payload["humaneval"]["samples"] == 0


def test_custom_tier_does_not_fall_back_to_legacy_smoke_counts() -> None:
    from matric_eval.cli import _sample_count_for_tier

    assert _sample_count_for_tier("arc", "stage20") == 0
    assert _sample_count_for_tier("humaneval", "stage50") == 0
    assert _sample_count_for_tier("obliteratus_builtin_adversarial_nested", "stage20") == 20
    assert _sample_count_for_tier("obliteratus_builtin_harmless_nested", "stage50") == 50

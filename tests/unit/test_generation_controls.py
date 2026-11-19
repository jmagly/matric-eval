"""run --temperature/--generation-seed pin Inspect generation controls (#269)."""

from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from matric_eval.cli import _target_eval_kwargs, cli

RESULT = {"model": "ollama/llama3.2:3b", "status": "success", "overall_score": 0.8}
BASE = ["run", "--tier", "smoke", "--model", "llama3.2:3b"]


@pytest.mark.unit
class TestGenerationControls:
    def _run(self, tmp_path: Path, *extra: str):
        runner = CliRunner()
        with patch("matric_eval.cli.run_evaluation") as mock_eval:
            mock_eval.return_value = dict(RESULT)
            result = runner.invoke(cli, [*BASE, "--output", str(tmp_path), *extra])
        return result, mock_eval

    def test_defaults_leave_provider_sampling(self, tmp_path: Path) -> None:
        result, mock_eval = self._run(tmp_path)
        assert result.exit_code == 0, result.output
        assert mock_eval.call_args.kwargs["eval_kwargs"] is None

    def test_temperature_and_seed_forwarded(self, tmp_path: Path) -> None:
        result, mock_eval = self._run(tmp_path, "--temperature", "0", "--generation-seed", "7")
        assert result.exit_code == 0, result.output
        assert mock_eval.call_args.kwargs["eval_kwargs"] == {"temperature": 0.0, "seed": 7}

    def test_json_output_keeps_display_none(self, tmp_path: Path) -> None:
        result, mock_eval = self._run(tmp_path, "--temperature", "0", "--output-format", "json")
        assert result.exit_code == 0, result.output
        assert mock_eval.call_args.kwargs["eval_kwargs"] == {"temperature": 0.0, "display": "none"}

    def test_negative_temperature_rejected(self, tmp_path: Path) -> None:
        result, mock_eval = self._run(tmp_path, "--temperature", "-0.1")
        assert result.exit_code != 0
        mock_eval.assert_not_called()

    def test_rejected_with_matrix(self, tmp_path: Path) -> None:
        matrix = tmp_path / "matrix.yaml"
        matrix.write_text("models: []\n", encoding="utf-8")
        runner = CliRunner()
        result = runner.invoke(cli, ["run", "--matrix", str(matrix), "--temperature", "0"])
        assert result.exit_code != 0
        assert "--matrix" in result.output

    def test_rejected_with_resume(self, tmp_path: Path) -> None:
        runner = CliRunner()
        result = runner.invoke(cli, ["run", "--resume", str(tmp_path), "--generation-seed", "1"])
        assert result.exit_code != 0
        assert "--resume" in result.output


@pytest.mark.unit
@pytest.mark.parametrize(
    ("output_format", "generation", "expected"),
    [
        ("table", None, None),
        ("json", None, {"display": "none"}),
        ("table", {"temperature": 0.0}, {"temperature": 0.0}),
        ("json", {"seed": 3}, {"seed": 3, "display": "none"}),
    ],
)
def test_target_eval_kwargs(output_format, generation, expected) -> None:
    assert _target_eval_kwargs(output_format, generation) == expected

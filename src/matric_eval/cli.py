"""
matric-eval CLI - Model evaluation runner.

Click-based CLI with rich progress reporting and JSON output support.
"""

import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Optional, cast

import click
from rich.console import Console
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.table import Table

from matric_eval.config import get_seed, get_settings, get_tier
from matric_eval.core.engine import EvaluationEngine
from matric_eval.data.cli import datasets
from matric_eval.logging import (
    EvalLogger,
    configure_logging,
    get_logger,
    set_context,
)
from matric_eval.models.detection import has_thinking_capability
from matric_eval.providers import get_provider, list_providers
from matric_eval.providers.base import ProviderConfig, ProviderConnectionError
from matric_eval.state import StateManager
from matric_eval.state.manager import Status
from matric_eval.studies.status_cli import study_run
from matric_eval.version import __version__

console = Console()
error_console = Console(stderr=True)

# Global logger instance
_cli_logger: EvalLogger | None = None


def get_cli_logger() -> EvalLogger:
    """Get CLI logger (initializes if needed)."""
    global _cli_logger
    if _cli_logger is None:
        _cli_logger = get_logger("cli")
    return _cli_logger


# =============================================================================
# Model Discovery
# =============================================================================


def get_ollama_models(max_size_gb: float = 15.0) -> list[dict]:
    """
    Query Ollama for available models under size threshold.

    Args:
        max_size_gb: Maximum model size in GB

    Returns:
        List of model dictionaries with name, size_gb, and size_str
    """
    try:
        result = subprocess.run(
            ["ollama", "list"],
            capture_output=True,
            text=True,
            check=True,
        )
    except subprocess.CalledProcessError as e:
        error_console.print(f"[red]Error querying Ollama:[/red] {e}")
        return []
    except FileNotFoundError:
        error_console.print("[red]Ollama not found. Is it installed?[/red]")
        return []

    models = []
    lines = result.stdout.strip().split("\n")[1:]  # Skip header

    for line in lines:
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) >= 3:
            name = parts[0]

            # Parse size (e.g., "5.0 GB", "986 MB")
            try:
                size_val = float(parts[2])
                size_unit = parts[3] if len(parts) > 3 else "GB"

                if size_unit == "MB":
                    size_gb = size_val / 1024
                elif size_unit == "GB":
                    size_gb = size_val
                else:
                    size_gb = size_val

                if size_gb <= max_size_gb:
                    models.append(
                        {
                            "name": name,
                            "size_gb": round(size_gb, 2),
                            "size_str": f"{size_val} {size_unit}",
                        }
                    )
            except (ValueError, IndexError):
                continue

    # Filter out embedding models by default
    return filter_models(models)


def filter_models(models: list[dict], exclude_patterns: list[str] | None = None) -> list[dict]:
    """
    Filter out embedding models and other non-chat models.

    Args:
        models: List of model dictionaries
        exclude_patterns: Patterns to exclude (defaults to common embedding models)

    Returns:
        Filtered list of models
    """
    exclude_patterns = exclude_patterns or [
        "embed",
        "snowflake",
        "nomic",
        "minilm",
        "mxbai",
    ]

    filtered = []
    for model in models:
        name_lower = model["name"].lower()
        if not any(pat in name_lower for pat in exclude_patterns):
            filtered.append(model)

    return filtered


# =============================================================================
# Benchmark Discovery
# =============================================================================


def get_available_benchmarks(with_descriptions: bool = False) -> list[str] | dict[str, str]:
    """
    Get list of available benchmarks from the task registry.

    Args:
        with_descriptions: If True, return dict mapping names to descriptions

    Returns:
        List of benchmark names or dict with descriptions
    """
    # Ensure all task modules are imported (triggers @register_benchmark decorators)
    import matric_eval.tasks  # noqa: F401
    from matric_eval.tasks.registry import get_registry

    registry = get_registry()
    benchmarks_info = registry.get_descriptions()
    for metadata in registry.list_metadata():
        if metadata.status.value != "stable":
            reason = f": {metadata.status_reason}" if metadata.status_reason else ""
            benchmarks_info[metadata.name] = (
                f"[{metadata.status.value}{reason}] {metadata.description}"
            )

    # Discover external datasets
    try:
        from matric_eval.discovery import get_external_datasets

        for name, dataset in get_external_datasets().items():
            if name not in benchmarks_info:  # Registered benchmarks take priority
                display_name = dataset.manifest.name or name
                desc = (
                    dataset.manifest.description
                    or f"{display_name} - External dataset ({dataset.total_samples:,} samples)"
                )
                benchmarks_info[name] = desc
    except Exception:
        pass  # Discovery failure shouldn't break CLI

    if with_descriptions:
        return benchmarks_info
    return list(benchmarks_info.keys())


# =============================================================================
# Evaluation Runner
# =============================================================================


@dataclass(frozen=True)
class EvaluationTarget:
    """A stable execution target used for checkpoint identity and resume."""

    checkpoint_model: str
    model: str
    thinking_mode: str | None = None

    def as_metadata(self) -> dict[str, str | None]:
        """Serialize the non-secret target configuration."""
        return {
            "checkpoint_model": self.checkpoint_model,
            "model": self.model,
            "thinking_mode": self.thinking_mode,
        }


def _sample_count_for_tier(benchmark: str, tier: str) -> int:
    """Read registry tiers without legacy smoke fallback for custom tiers."""
    if tier in {"smoke", "quick", "full"}:
        from matric_eval.config import get_sample_count

        return get_sample_count(benchmark, tier)
    from matric_eval.tasks.registry import get_registry

    return get_registry().get_sample_count(benchmark, tier)


def _resolve_benchmarks(tier: str, selected: tuple[str, ...] = ()) -> list[str]:
    """Resolve a concrete benchmark list for immutable run metadata."""
    if selected:
        return list(selected)

    available = get_available_benchmarks()
    if not isinstance(available, list):
        raise TypeError("Benchmark discovery returned descriptions instead of names")
    return [name for name in available if _sample_count_for_tier(name, tier) > 0]


def _thinking_modes(model: str, thinking: str) -> list[str | None]:
    """Resolve configured thinking modes for one model."""
    if thinking == "auto":
        return ["off"] if has_thinking_capability(model) else [None]
    if thinking == "both":
        return ["on", "off"] if has_thinking_capability(model) else [None]
    if thinking in ("on", "off"):
        return [thinking]
    return [None]


def _build_targets(models: list[dict[str, Any]], thinking: str) -> list[EvaluationTarget]:
    """Build checkpoint-safe targets from discovered models."""
    targets: list[EvaluationTarget] = []
    for model_info in models:
        model = str(model_info["name"])
        for thinking_mode in _thinking_modes(model, thinking):
            checkpoint_model = model
            if thinking_mode is not None:
                checkpoint_model = f"{model}#thinking={thinking_mode}"
            targets.append(
                EvaluationTarget(
                    checkpoint_model=checkpoint_model,
                    model=model,
                    thinking_mode=thinking_mode,
                )
            )
    return targets


def _load_targets(metadata: dict[str, Any], models: list[str]) -> list[EvaluationTarget]:
    """Load target configuration, with compatibility for legacy checkpoints."""
    configuration = metadata.get("configuration", {})
    records = configuration.get("targets", []) if isinstance(configuration, dict) else []
    if not records:
        return [EvaluationTarget(checkpoint_model=model, model=model) for model in models]

    targets = [
        EvaluationTarget(
            checkpoint_model=str(record["checkpoint_model"]),
            model=str(record["model"]),
            thinking_mode=record.get("thinking_mode"),
        )
        for record in records
    ]
    if {target.checkpoint_model for target in targets} != set(models):
        raise ValueError("Checkpoint targets do not match run state models")
    return targets


def _result_path(output_dir: Path, target: EvaluationTarget) -> Path:
    """Return the stable result path for an execution target."""
    safe_name = target.checkpoint_model
    for character in (":", "/", "#", "="):
        safe_name = safe_name.replace(character, "_")
    return output_dir / f"{safe_name}.json"


def _create_provider(
    provider_name: str | None,
    provider_url: str | None,
    api_key: str | None,
) -> Any:
    """Create a provider without persisting credentials in run metadata."""
    if provider_name is None:
        return None

    config = ProviderConfig()
    if provider_url:
        config.base_url = provider_url
    if api_key:
        config.api_key = api_key
    try:
        return get_provider(provider_name, config)
    except ValueError as exc:
        choices = ", ".join(list_providers())
        raise click.ClickException(f"{exc}. Available providers: {choices}") from exc


def run_evaluation(
    model: str,
    tier: str = "smoke",
    benchmarks: Optional[list[str]] = None,
    output_dir: Optional[Path] = None,
    thinking_mode: Optional[str] = None,
    provider: Any = None,
    judge_spec: Optional[str] = None,
    state_manager: StateManager | None = None,
    checkpoint_model: str | None = None,
    eval_kwargs: dict[str, Any] | None = None,
    result_format: str = "legacy",
) -> dict[str, Any]:
    """
    Run evaluation using the synchronous engine.

    Args:
        model: Model name (e.g., 'llama3.2:3b')
        tier: Evaluation tier (smoke, quick, full)
        benchmarks: Specific benchmarks to run (None = all for tier)
        output_dir: Output directory for logs
        thinking_mode: Thinking mode ("on", "off", or None)
        provider: Provider instance. If None, defaults to Ollama behavior.
        judge_spec: Optional judge specification (e.g., "ollama:llama3.1:8b")
        state_manager: Optional persistent run checkpoint
        checkpoint_model: Stable target key used by the checkpoint
        eval_kwargs: Pinned Inspect generation controls from a qualified matrix

    Returns:
        Results dictionary
    """
    # If no provider given, use legacy ollama/ prefix behavior
    if provider is None:
        from inspect_ai._util.registry import (
            registry_find,
            registry_info,
            registry_unqualified_name,
        )

        registered = {
            registry_unqualified_name(registry_info(item))
            for item in registry_find(lambda info: info.type == "modelapi")
        }
        if model.split("/", 1)[0] not in registered:
            model = f"ollama/{model}"

    # Determine which benchmarks to run
    if benchmarks is None:
        # Run all benchmarks with samples > 0 in this tier
        tier_config = get_tier(tier)
        benchmarks = [
            name for name in get_available_benchmarks() if getattr(tier_config, name, 0) > 0
        ]

    # Create engine and run
    engine = EvaluationEngine(
        model=model,
        tier=tier,
        log_dir=output_dir / "logs" if output_dir else None,
        thinking_mode=thinking_mode,
        provider=provider,
        judge_spec=judge_spec,
    )

    return engine.run_all(
        benchmarks,
        checkpoint=state_manager is not None,
        state_manager=state_manager,
        checkpoint_model=checkpoint_model,
        **cast(
            dict[str, Any], {"result_format": result_format} if result_format != "legacy" else {}
        ),
        **(eval_kwargs or {}),
    )


def _target_eval_kwargs(
    output_format: str, generation: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Merge presentation and explicit generation controls for one target run."""
    kwargs: dict[str, Any] = dict(generation or {})
    if output_format == "json":
        kwargs["display"] = "none"
    return kwargs or None


def _execute_targets(
    targets: list[EvaluationTarget],
    benchmark_plan: dict[str, list[str]],
    tier: str,
    output_dir: Path,
    output_format: str,
    provider: Any,
    judge_spec: str | None,
    state_manager: StateManager,
    result_format: str = "legacy",
    generation: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Execute fresh or resumed targets through the same engine path.

    ``generation`` holds explicit Inspect generation controls (temperature,
    seed) applied to every evaluation; None keeps provider defaults.
    """
    logger = get_cli_logger()
    all_results: list[dict[str, Any]] = []

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
        TimeElapsedColumn(),
        console=console if output_format != "json" else None,
        disable=output_format == "json",
    ) as progress:
        task = progress.add_task(f"Evaluating {len(targets)} target(s)...", total=len(targets))

        for target in targets:
            set_context(model=target.model)
            benchmarks = benchmark_plan[target.checkpoint_model]
            logger.info(
                "Starting model evaluation",
                extra={
                    "model": target.model,
                    "checkpoint_model": target.checkpoint_model,
                    "tier": tier,
                    "benchmarks": benchmarks,
                },
            )
            if output_format != "json":
                progress.update(task, description=f"Evaluating {target.checkpoint_model}...")

            try:
                result = run_evaluation(
                    model=target.model,
                    tier=tier,
                    benchmarks=benchmarks,
                    output_dir=output_dir,
                    thinking_mode=target.thinking_mode,
                    provider=provider,
                    judge_spec=judge_spec,
                    state_manager=state_manager,
                    checkpoint_model=target.checkpoint_model,
                    eval_kwargs=_target_eval_kwargs(output_format, generation),
                    **cast(
                        dict[str, Any],
                        {"result_format": result_format} if result_format != "legacy" else {},
                    ),
                )
                if result_format == "legacy":
                    result.setdefault("checkpoint_model", target.checkpoint_model)
                all_results.append(result)
                _result_path(output_dir, target).write_text(
                    json.dumps(result, indent=2, allow_nan=False)
                )

                logger.info(
                    "Model evaluation complete",
                    extra={
                        "model": target.model,
                        "checkpoint_model": target.checkpoint_model,
                        "overall_score": result.get("overall_score", 0),
                        "status": result.get("status"),
                        "thinking_mode": target.thinking_mode,
                    },
                )
            except Exception as exc:
                logger.error(
                    "Model evaluation failed",
                    extra={
                        "model": target.model,
                        "checkpoint_model": target.checkpoint_model,
                        "error": "result_projection_unavailable"
                        if result_format == "v2"
                        else str(exc),
                    },
                    exc_info=result_format != "v2",
                )
                error_result = {
                    "model": target.model,
                    "checkpoint_model": target.checkpoint_model,
                    "tier": tier,
                    "status": "error",
                    "error": str(exc),
                }
                if result_format == "v2":
                    from matric_eval.results.consumer import ConsumerFailure

                    error_result = ConsumerFailure(
                        run_id=state_manager.load_run_state().run_id,
                        model_id=target.model,
                        execution="unknown",
                        reason="result_projection_unavailable",
                    ).model_dump()
                all_results.append(error_result)
                if output_format != "json" and result_format == "legacy":
                    raise click.ClickException(
                        f"Error evaluating {target.checkpoint_model}: {exc}"
                    ) from exc
            finally:
                progress.advance(task)

    return all_results


def _emit_versioned_results(
    results: list[dict[str, Any]], output_dir: Path, output_format: str
) -> None:
    from matric_eval.results.consumer import (
        ConsumerFailure,
        ResultCollection,
        write_consumer_result,
    )
    from matric_eval.results.contract import ResultEnvelope

    envelopes = [
        ResultEnvelope.model_validate(item) for item in results if "result_schema_version" in item
    ]
    failures = [
        ConsumerFailure.model_validate(item)
        for item in results
        if "result_schema_version" not in item
    ]
    collection = ResultCollection(results=envelopes, failures=failures)
    (output_dir / "summary.json").write_text(write_consumer_result(collection) + "\n")
    if not envelopes:
        raise click.ClickException(
            "result_projection_unavailable; retained collection contains execution failures"
        )
    wire = envelopes[0] if len(envelopes) == 1 and not failures else collection
    if output_format == "json":
        click.echo(write_consumer_result(wire))
    else:
        for item in envelopes:
            console.print(
                f"{item.model_id}: {item.execution}; overall={item.overall_estimate.value}"
            )
        if failures:
            console.print(f"{len(failures)} result projection(s) unavailable; see summary.json")


# =============================================================================
# CLI Commands
# =============================================================================


@click.group()
@click.version_option(version=__version__)
@click.option(
    "--log-level",
    type=click.Choice(["debug", "info", "warning", "error"], case_sensitive=False),
    default="info",
    help="Set logging level (default: info)",
)
@click.option(
    "--log-json",
    is_flag=True,
    help="Output logs in JSON format (useful for log aggregation)",
)
@click.option(
    "--log-file",
    type=click.Path(path_type=Path),
    help="Write logs to file in addition to console",
)
@click.pass_context
def cli(ctx: click.Context, log_level: str, log_json: bool, log_file: Path | None):
    """
    matric-eval - Consolidated model evaluation framework.

    Evaluate LLM models across multiple providers using standardized benchmarks.
    """
    # Store config in context for subcommands
    ctx.ensure_object(dict)
    ctx.obj["log_level"] = log_level
    ctx.obj["log_json"] = log_json
    ctx.obj["log_file"] = log_file

    # Configure logging
    configure_logging(
        level=log_level.upper(),
        console=True,
        file=str(log_file) if log_file else None,
        json_format=log_json,
        color=not log_json,
    )

    logger = get_cli_logger()
    logger.debug("CLI initialized", extra={"level": log_level, "json_mode": log_json})


@cli.command()
@click.option(
    "--tier",
    type=click.Choice(["smoke", "quick", "full", "stage20", "stage50"], case_sensitive=False),
    default="smoke",
    help="Evaluation tier (smoke=5 samples, quick=75, full=all)",
)
@click.option(
    "--model",
    type=str,
    help=(
        "Specific model to evaluate (e.g., llama3.2:3b). "
        "If omitted, evaluates all models under --max-size."
    ),
)
@click.option(
    "--benchmark",
    type=str,
    multiple=True,
    help=(
        "Specific benchmark(s) to run. May be repeated. "
        "If omitted, runs all benchmarks for the tier."
    ),
)
@click.option(
    "--max-size",
    type=float,
    default=15.0,
    help="Maximum model size in GB (default: 15.0)",
)
@click.option(
    "--output",
    type=click.Path(path_type=Path),
    default="results",
    help="Output directory for results (default: ./results)",
)
@click.option(
    "--output-format",
    type=click.Choice(["table", "json"], case_sensitive=False),
    default="table",
    help="Output format (default: table)",
)
@click.option(
    "--thinking",
    type=click.Choice(["auto", "on", "off", "both"], case_sensitive=False),
    default="auto",
    help=("Thinking mode for capable models (auto=detect, on=enable, off=disable, both=run twice)"),
)
@click.option(
    "--provider",
    "provider_name",
    type=str,
    default=None,
    help="Inference provider (ollama, llama-cpp, vllm, openrouter, chutes). Default: ollama.",
)
@click.option(
    "--provider-url",
    type=str,
    default=None,
    help="Override the provider's base URL (e.g., http://localhost:8080)",
)
@click.option(
    "--api-key",
    type=str,
    default=None,
    help="API key for authenticated providers (openrouter, chutes). Can also use env vars.",
)
@click.option(
    "--matrix",
    "matrix_file",
    type=click.Path(exists=True, path_type=Path),
    default=None,
    help="YAML evaluation matrix config file for multi-provider runs.",
)
@click.option(
    "--judge",
    "judge_spec",
    type=str,
    default=None,
    help=(
        "LLM judge for subjective evaluation (e.g., ollama:llama3.1:8b). "
        "Adds judge scoring alongside deterministic scorers."
    ),
)
@click.option(
    "--resume",
    type=str,
    help="Resume from checkpoint (provide run-id or path to run directory)",
)
@click.option(
    "--fill-gaps",
    is_flag=True,
    help="When resuming, only fill gaps (incomplete/missing benchmarks)",
)
@click.option(
    "--result-format",
    type=click.Choice(["legacy", "v2"]),
    default="legacy",
    help="Result wire schema; separate from presentation format.",
)
@click.option(
    "--temperature",
    type=click.FloatRange(min=0.0),
    default=None,
    help="Generation temperature for every evaluation (e.g. 0 for greedy). Default: provider default.",
)
@click.option(
    "--generation-seed",
    type=int,
    default=None,
    help="Generation seed passed to the model. EVAL_SEED only controls sample selection.",
)
def run(
    tier: str,
    model: Optional[str],
    benchmark: tuple[str, ...],
    max_size: float,
    output: Path,
    output_format: str,
    thinking: str,
    provider_name: Optional[str],
    provider_url: Optional[str],
    api_key: Optional[str],
    matrix_file: Optional[Path],
    judge_spec: Optional[str],
    resume: Optional[str],
    fill_gaps: bool,
    result_format: str,
    temperature: Optional[float] = None,
    generation_seed: Optional[int] = None,
):
    """
    Run model evaluation.

    Examples:

        # Run smoke test on specific model
        matric-eval run --tier smoke --model llama3.2:3b

        # Run quick evaluation on all small models
        matric-eval run --tier quick --max-size 5.0

        # Run specific benchmark only
        matric-eval run --tier smoke --model llama3.2:3b --benchmark humaneval

        # Resume from checkpoint
        matric-eval run --resume run-2024-01-20T10-30-00

        # Fill gaps in incomplete run
        matric-eval run --resume run-2024-01-20T10-30-00 --fill-gaps

        # Output as JSON
        matric-eval run --tier smoke --model llama3.2:3b --output-format json
    """
    # Suppress console logging when JSON output is requested (clean stdout)
    if output_format == "json":
        configure_logging(level="ERROR", console=False)

    logger = get_cli_logger()

    generation: dict[str, Any] = {}
    if temperature is not None:
        generation["temperature"] = temperature
    if generation_seed is not None:
        generation["seed"] = generation_seed
    if generation and matrix_file:
        raise click.UsageError(
            "--temperature/--generation-seed cannot be combined with --matrix; "
            "matrix model specs pin their own sampler"
        )
    if generation and resume:
        raise click.UsageError(
            "--temperature/--generation-seed cannot be combined with --resume; "
            "start a fresh run to change generation controls"
        )

    # Handle matrix-based evaluation
    if matrix_file:
        if resume:
            raise click.UsageError("--matrix and --resume cannot be used together")
        from matric_eval.providers.matrix import EvaluationMatrix

        matrix = EvaluationMatrix.from_yaml(matrix_file)
        _run_matrix_evaluation(
            matrix, output, output_format, thinking, tier, result_format=result_format
        )
        return

    timestamp = datetime.now().strftime("%Y-%m-%dT%H-%M-%S")

    if resume:
        logger.info("Attempting to resume run", extra={"resume_path": resume})
        output_dir = Path(resume) if Path(resume).is_dir() else output / resume
        if not output_dir.exists():
            raise click.ClickException(f"Run directory not found: {output_dir}")

        state_manager = StateManager(output_dir)
        try:
            run_state = state_manager.load_run_state()
            metadata = state_manager.load_metadata()
        except Exception as exc:
            raise click.ClickException(f"Invalid checkpoint state at {output_dir}: {exc}") from exc

        if run_state.status == Status.COMPLETED:
            raise click.ClickException(f"Run is already complete: {run_state.run_id}")
        if state_manager.is_locked():
            raise click.ClickException(
                f"Run is locked: {state_manager.lock_file}. "
                "Use 'matric-eval validate <run> --force-unlock' only for a stale lock."
            )

        attempted = []
        if (
            run_state.status != Status.PENDING
            or run_state.current_model is not None
            or run_state.current_benchmark is not None
            or run_state.completed_models
        ):
            attempted.append("run_state_not_pristine")
        for checkpoint_model in run_state.models:
            historical = state_manager.load_model_state(checkpoint_model)
            if historical is None or set(historical.benchmarks) != set(run_state.benchmarks):
                attempted.append("model_state_missing_or_incomplete")
            elif historical.status != Status.PENDING:
                attempted.append("model_state_not_pristine")
            if historical is not None:
                attempted.extend(
                    f"{checkpoint_model}/{name}"
                    for name, item in historical.benchmarks.items()
                    if item.status != Status.PENDING or item.result is not None or item.problems
                )
        if attempted:
            raise click.ClickException(
                "legacy_unverified: benchmark checkpoints cannot authorize automatic reuse or replay. "
                "Existing files are preserved. Start a new run without --resume, or use "
                "EvaluationEngine.run_recoverable_benchmark with a new recovery directory. "
                "Interrupted external requests require manual reconciliation."
            )

        configuration = metadata.get("configuration", {})
        if not isinstance(configuration, dict):
            raise click.ClickException("Invalid checkpoint configuration")

        stored_provider = configuration.get("provider")
        if provider_name is not None and "provider" in configuration:
            if provider_name != stored_provider:
                raise click.ClickException("--provider does not match the checkpoint")
        effective_provider_name = provider_name or stored_provider

        stored_provider_url = configuration.get("provider_url")
        if provider_url is not None and stored_provider_url not in (None, provider_url):
            raise click.ClickException("--provider-url does not match the checkpoint")
        effective_provider_url = provider_url or stored_provider_url

        stored_judge = configuration.get("judge_spec")
        if judge_spec is not None and stored_judge not in (None, judge_spec):
            raise click.ClickException("--judge does not match the checkpoint")
        effective_judge = judge_spec or stored_judge

        active_provider = _create_provider(
            str(effective_provider_name) if effective_provider_name else None,
            str(effective_provider_url) if effective_provider_url else None,
            api_key,
        )
        try:
            targets = _load_targets(metadata, run_state.models)
        except (KeyError, TypeError, ValueError) as exc:
            raise click.ClickException(f"Invalid checkpoint configuration: {exc}") from exc
        resume_work = state_manager.get_resume_work()
        if not resume_work:
            state_manager.refresh_run_progress()
            console.print("[green]No gaps found - run is complete.[/green]")
            return

        heading = "RESUMING RUN - FILLING GAPS" if fill_gaps else "RESUMING RUN"
        if output_format != "json":
            console.print(f"\n[bold]{heading}[/bold]")
            console.print("Checkpoint granularity: benchmark")
            console.print(f"Run directory: {output_dir}\n")
            for checkpoint_model, benchmarks in resume_work.items():
                console.print(f"  {checkpoint_model}: {', '.join(benchmarks)}")
            console.print()

        targets_to_run = [target for target in targets if target.checkpoint_model in resume_work]
        benchmark_plan = {
            target.checkpoint_model: run_state.benchmarks for target in targets_to_run
        }
        try:
            state_manager.acquire_lock()
        except RuntimeError as exc:
            raise click.ClickException(str(exc)) from exc
        settings = get_settings()
        previous_seed = settings.seed
        settings.seed = run_state.seed
        try:
            resumed_results = _execute_targets(
                targets_to_run,
                benchmark_plan,
                run_state.tier,
                output_dir,
                output_format,
                active_provider,
                str(effective_judge) if effective_judge else None,
                state_manager,
                **cast(
                    dict[str, Any],
                    {"result_format": result_format} if result_format != "legacy" else {},
                ),
            )
            state_manager.refresh_run_progress()
            all_results = (
                resumed_results
                if result_format == "v2"
                else [
                    state_manager.build_model_result(target.checkpoint_model, target.model)
                    for target in targets
                ]
            )
            for target, result in zip(targets, all_results, strict=True):
                _result_path(output_dir, target).write_text(json.dumps(result, indent=2))
        finally:
            settings.seed = previous_seed
            state_manager.release_lock()
        tier = run_state.tier
    else:
        active_provider = _create_provider(provider_name, provider_url, api_key)
        logger.info("Discovering models", extra={"max_size_gb": max_size, "specific_model": model})

        if model:
            models_to_eval = [{"name": model, "size_gb": 0, "size_str": "unknown"}]
        elif active_provider:
            try:
                provider_models = active_provider.list_models(max_size_gb=max_size)
            except ProviderConnectionError as exc:
                raise click.ClickException(
                    f"Error querying {active_provider.display_name}: {exc}"
                ) from exc
            models_to_eval = [
                {"name": item.name, "size_gb": item.size_gb, "size_str": f"{item.size_gb} GB"}
                for item in provider_models
            ]
        else:
            models_to_eval = get_ollama_models(max_size)

        if not models_to_eval:
            raise click.ClickException("No models found to evaluate")

        benchmarks_to_run = _resolve_benchmarks(tier, benchmark)
        if not benchmarks_to_run:
            raise click.ClickException(f"No benchmarks are enabled for tier '{tier}'")
        targets = _build_targets(models_to_eval, thinking)
        output_dir = output / f"run-{timestamp}"
        output_dir.mkdir(parents=True, exist_ok=True)

        state_manager = StateManager(output_dir)
        state_manager.initialize_run(
            run_id=output_dir.name,
            tier=tier,
            seed=get_seed(),
            models=[target.checkpoint_model for target in targets],
            benchmarks=benchmarks_to_run,
            metadata={
                "targets": [target.as_metadata() for target in targets],
                "provider": provider_name,
                "provider_url": provider_url,
                "judge_spec": judge_spec,
                "thinking": thinking,
            },
        )

        logger.info(
            "Starting evaluation run",
            extra={
                "tier": tier,
                "targets": len(targets),
                "benchmarks": benchmarks_to_run,
                "output_dir": str(output_dir),
            },
        )
        if output_format != "json":
            console.print(f"\n[bold]MATRIC-EVAL - {tier.upper()} tier[/bold]")
            console.print(f"Targets: {len(targets)}")
            console.print(f"Max size: {max_size}GB")
            console.print(f"Output: {output_dir}")
            console.print(f"Benchmarks: {', '.join(benchmarks_to_run)}")
            if judge_spec:
                console.print(f"Judge: {judge_spec}")
            console.print()

        benchmark_plan = {target.checkpoint_model: benchmarks_to_run for target in targets}
        try:
            all_results = _execute_targets(
                targets,
                benchmark_plan,
                tier,
                output_dir,
                output_format,
                active_provider,
                judge_spec,
                state_manager,
                generation=generation or None,
                **cast(
                    dict[str, Any],
                    {"result_format": result_format} if result_format != "legacy" else {},
                ),
            )
        finally:
            state_manager.release_lock()

    if result_format == "v2":
        _emit_versioned_results(all_results, output_dir, output_format)
        return

    # Save summary
    successful = len([r for r in all_results if r.get("status") == "success"])
    failed = len([r for r in all_results if r.get("status") == "error"])

    summary = {
        "timestamp": timestamp,
        "tier": tier,
        "models_evaluated": len(all_results),
        "successful": successful,
        "failed": failed,
        "output_dir": str(output_dir),
        "results": all_results,
    }

    summary_file = output_dir / "summary.json"
    summary_file.write_text(json.dumps(summary, indent=2))

    logger.info(
        "Evaluation run complete",
        extra={
            "models_evaluated": len(all_results),
            "successful": successful,
            "failed": failed,
            "output_dir": str(output_dir),
        },
    )

    # Output results
    if output_format == "json":
        # For single model, output just the result; for multiple, output summary
        if len(all_results) == 1:
            click.echo(
                json.dumps(
                    {**all_results[0], "output_dir": str(output_dir)}, indent=2, allow_nan=False
                )
            )
        else:
            click.echo(json.dumps(summary, indent=2, allow_nan=False))
    else:
        # Table output
        console.print("\n[bold]RESULTS SUMMARY[/bold]")

        table = Table(show_header=True, header_style="bold cyan")
        table.add_column("Rank", style="dim", width=6)
        table.add_column("Model", style="cyan")
        table.add_column("Overall Score", justify="right")
        table.add_column("Status", justify="center")

        # Sort by overall score
        ranked = sorted(
            [r for r in all_results if r.get("status") == "success"],
            key=lambda x: (
                float(x["overall_score"]) if x.get("overall_score") is not None else float("-inf")
            ),
            reverse=True,
        )

        for i, result in enumerate(ranked[:10], 1):
            score = result.get("overall_score")
            score_str = f"{score:.1%}" if score is not None else "unavailable"
            status = "[green]✓[/green]" if result.get("status") == "success" else "[red]✗[/red]"

            # Extract model name (remove ollama/ prefix if present)
            model_display = result["model"].replace("ollama/", "")

            table.add_row(
                f"#{i}",
                model_display,
                score_str,
                status,
            )

        console.print(table)
        console.print(f"\n[dim]Results saved to: {output_dir}[/dim]")


@cli.command()
@click.argument("run_id")
@click.option(
    "--output",
    type=click.Path(path_type=Path),
    default="results",
    help="Results directory (default: ./results)",
)
@click.option(
    "--force-unlock",
    is_flag=True,
    help="Force unlock if lock file exists",
)
@click.option(
    "--output-format",
    type=click.Choice(["table", "json"], case_sensitive=False),
    default="table",
    help="Output format (default: table)",
)
def validate(
    run_id: str,
    output: Path,
    force_unlock: bool,
    output_format: str,
):
    """
    Validate run completeness and check for gaps.

    Examples:

        # Check run completeness
        matric-eval validate run-2024-01-20T10-30-00

        # Force unlock stale lock
        matric-eval validate run-2024-01-20T10-30-00 --force-unlock

        # Output as JSON
        matric-eval validate run-2024-01-20T10-30-00 --output-format json
    """
    # Determine run directory
    if Path(run_id).is_dir():
        run_dir = Path(run_id)
    else:
        run_dir = output / run_id

    if not run_dir.exists():
        error_console.print(f"[red]Error:[/red] Run directory not found: {run_dir}")
        sys.exit(1)

    # Load state manager
    state_manager = StateManager(run_dir)

    # Handle force unlock
    if force_unlock:
        if state_manager.is_locked():
            state_manager.release_lock(force=True)
            console.print(f"[green]Lock released:[/green] {state_manager.lock_file}")
        else:
            console.print("[yellow]No lock file found[/yellow]")

    # Load run state
    try:
        run_state = state_manager.load_run_state()
    except FileNotFoundError:
        error_console.print(f"[red]Error:[/red] No state file found in {run_dir}")
        sys.exit(1)

    # Find gaps
    gaps = state_manager.find_gaps()

    validation_result = {
        "run_id": run_state.run_id,
        "tier": run_state.tier,
        "status": run_state.status.value,
        "started_at": run_state.started_at,
        "updated_at": run_state.updated_at,
        "total_models": len(run_state.models),
        "total_benchmarks": len(run_state.benchmarks),
        "is_complete": len(gaps) == 0,
        "gaps": gaps,
        "is_locked": state_manager.is_locked(),
    }

    if output_format == "json":
        console.print(json.dumps(validation_result, indent=2))
    else:
        # Table output
        console.print(f"\n[bold]RUN VALIDATION: {run_state.run_id}[/bold]\n")

        info_table = Table(show_header=False)
        info_table.add_column("Field", style="cyan")
        info_table.add_column("Value")

        info_table.add_row("Tier", run_state.tier)
        info_table.add_row("Status", run_state.status.value)
        info_table.add_row("Started", run_state.started_at)
        info_table.add_row("Updated", run_state.updated_at)
        info_table.add_row("Models", str(len(run_state.models)))
        info_table.add_row("Benchmarks", str(len(run_state.benchmarks)))
        info_table.add_row("Locked", "Yes" if state_manager.is_locked() else "No")

        console.print(info_table)
        console.print()

        if gaps:
            console.print("[yellow]GAPS FOUND:[/yellow]\n")

            gaps_table = Table(show_header=True, header_style="bold yellow")
            gaps_table.add_column("Model", style="cyan")
            gaps_table.add_column("Benchmark")
            gaps_table.add_column("Status")
            gaps_table.add_column("Progress", justify="right")

            for model, benchmarks in gaps.items():
                for benchmark, gap_info in benchmarks.items():
                    status = gap_info["status"]
                    if status == "not_started":
                        progress = "0/0"
                    else:
                        progress = f"{gap_info['completed']}/{gap_info['total']}"

                    gaps_table.add_row(model, benchmark, status, progress)

            console.print(gaps_table)
            console.print(
                "\n[yellow]Run is incomplete. Use --resume --fill-gaps to complete.[/yellow]"
            )
        else:
            console.print("[green]Run is complete - no gaps found![/green]")


@cli.command("list-models")
@click.option(
    "--max-size",
    type=float,
    default=15.0,
    help="Maximum model size in GB (default: 15.0)",
)
@click.option(
    "--output-format",
    type=click.Choice(["table", "json"], case_sensitive=False),
    default="table",
    help="Output format (default: table)",
)
def list_models(max_size: float, output_format: str):
    """
    List available Ollama models.

    Examples:

        # List all models under 15GB
        matric-eval list-models

        # List only small models
        matric-eval list-models --max-size 5.0

        # Output as JSON
        matric-eval list-models --output-format json
    """
    models = get_ollama_models(max_size)

    if not models:
        error_console.print("[red]No models found.[/red]")
        error_console.print("Try running: [bold]ollama pull llama3.2:3b[/bold]")
        sys.exit(1)

    if output_format == "json":
        console.print(json.dumps(models, indent=2))
    else:
        console.print(f"\n[bold]Available models under {max_size}GB:[/bold]\n")

        table = Table(show_header=True, header_style="bold cyan")
        table.add_column("Model", style="cyan")
        table.add_column("Size", justify="right")

        for model in sorted(models, key=lambda x: x["size_gb"]):
            table.add_row(model["name"], model["size_str"])

        console.print(table)
        console.print(f"\n[dim]Total: {len(models)} models[/dim]")


@cli.command("list-benchmarks")
@click.option(
    "--tier",
    type=click.Choice(["smoke", "quick", "full", "stage20", "stage50"], case_sensitive=False),
    help="Show sample counts for specific tier",
)
@click.option(
    "--output-format",
    type=click.Choice(["table", "json"], case_sensitive=False),
    default="table",
    help="Output format (default: table)",
)
def list_benchmarks(tier: Optional[str], output_format: str):
    """
    List registered and discovered benchmarks, including unavailable entries.

    Examples:

        # List all benchmarks
        matric-eval list-benchmarks

        # Show sample counts for smoke tier
        matric-eval list-benchmarks --tier smoke

        # Output as JSON
        matric-eval list-benchmarks --output-format json
    """
    benchmarks_info = get_available_benchmarks(with_descriptions=True)

    if output_format == "json":
        if tier:
            # Include tier info from the same registry-aware source used by runs.
            output = {
                name: {
                    "description": desc,
                    "samples": _sample_count_for_tier(name, tier),
                }
                for name, desc in benchmarks_info.items()
            }
            click.echo(json.dumps(output, indent=2))
        else:
            click.echo(json.dumps(benchmarks_info, indent=2))
    else:
        console.print("\n[bold]Benchmarks:[/bold]\n")

        table = Table(show_header=True, header_style="bold cyan")
        table.add_column("Benchmark", style="cyan")
        table.add_column("Status")
        table.add_column("Description")

        from matric_eval.tasks.registry import get_registry

        registry = get_registry()

        def benchmark_status(name: str) -> str:
            metadata = registry.get(name)
            return metadata.status.value if metadata is not None else "external"

        if tier:
            table.add_column(f"{tier.capitalize()} Samples", justify="right")

            for name, desc in benchmarks_info.items():
                samples = _sample_count_for_tier(name, tier)
                table.add_row(name, benchmark_status(name), desc, str(samples))
        else:
            for name, desc in benchmarks_info.items():
                table.add_row(name, benchmark_status(name), desc)

        console.print(table)
        console.print(f"\n[dim]Total: {len(benchmarks_info)} benchmarks[/dim]")


@cli.command("audit-benchmarks")
@click.option(
    "--live",
    is_flag=True,
    help="Probe public canonical sources without downloading benchmark payloads.",
)
@click.option(
    "--output-format",
    type=click.Choice(["table", "json"], case_sensitive=False),
    default="table",
    help="Output format (default: table).",
)
@click.option(
    "--output",
    type=click.Path(path_type=Path),
    help="Retain the machine-readable audit report at this path.",
)
@click.option(
    "--fail-on-error/--no-fail-on-error",
    default=True,
    help="Exit nonzero when audit errors are present.",
)
def audit_benchmarks(
    live: bool,
    output_format: str,
    output: Path | None,
    fail_on_error: bool,
) -> None:
    """Audit benchmark source health, revisions, protocols, and lifecycle state."""
    from matric_eval.freshness import audit_registry

    report = audit_registry(live=live)
    serialized = json.dumps(report, indent=2)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(serialized + "\n", encoding="utf-8")

    if output_format == "json":
        click.echo(serialized)
    else:
        table = Table(show_header=True, header_style="bold cyan")
        table.add_column("Benchmark", style="cyan")
        table.add_column("Classification")
        table.add_column("Errors", justify="right")
        table.add_column("Warnings", justify="right")
        for benchmark in report["benchmarks"]:
            findings = benchmark["findings"]
            errors = sum(item["severity"] == "error" for item in findings)
            warnings = sum(item["severity"] == "warning" for item in findings)
            table.add_row(
                benchmark["name"],
                benchmark["classification"],
                str(errors),
                str(warnings),
            )
        console.print(table)
        summary = report["summary"]
        console.print(
            f"\n[dim]{summary['benchmarks']} benchmarks; "
            f"{summary['error']} errors; {summary['warning']} warnings[/dim]"
        )

    if fail_on_error and report["summary"]["error"]:
        raise click.exceptions.Exit(1)


@cli.command("validate-study")
@click.argument(
    "protocol",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
)
@click.option(
    "--output-format",
    type=click.Choice(["table", "json"], case_sensitive=False),
    default="table",
    help="Output format (default: table).",
)
@click.option(
    "--output",
    type=click.Path(path_type=Path),
    help="Retain the validation summary as JSON.",
)
def validate_study(protocol: Path, output_format: str, output: Path | None) -> None:
    """Validate a preregistered matched-comparison study protocol."""
    from matric_eval.studies import StudyProtocol

    try:
        study = StudyProtocol.from_yaml(protocol)
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc

    summary = study.summary()
    serialized = json.dumps(summary, indent=2)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(serialized + "\n", encoding="utf-8")

    if output_format == "json":
        click.echo(serialized)
        return

    table = Table(show_header=True, header_style="bold cyan")
    table.add_column("Field", style="cyan")
    table.add_column("Value")
    table.add_row("Study", study.id)
    table.add_row("Status", "valid")
    table.add_row("Seed", str(study.seed))
    table.add_row("Models", str(len(study.models)))
    table.add_row("Benchmarks", str(len(study.benchmarks)))
    table.add_row("Pilot / model", str(study.pilot_samples_per_model))
    table.add_row("Full / model", str(study.full_samples_per_model))
    table.add_row("Protocol SHA-256", study.canonical_sha256)
    console.print(table)


@cli.command("build-study-manifest")
@click.argument(
    "protocol",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
)
@click.argument(
    "id_catalog",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
)
@click.option(
    "--cohort",
    type=click.Choice(["pilot", "full"], case_sensitive=False),
    required=True,
)
@click.option(
    "--output",
    type=click.Path(dir_okay=False, path_type=Path),
    required=True,
)
def build_study_manifest(
    protocol: Path,
    id_catalog: Path,
    cohort: str,
    output: Path,
) -> None:
    """Build a deterministic ordered sample manifest from canonical IDs."""
    from matric_eval.studies import StudyProtocol

    try:
        study = StudyProtocol.from_yaml(protocol)
        catalog = json.loads(id_catalog.read_text(encoding="utf-8"))
        if not isinstance(catalog, dict) or not all(
            isinstance(key, str) and isinstance(value, list) for key, value in catalog.items()
        ):
            raise ValueError("ID catalog must map allocation IDs to lists of canonical IDs")
        manifest = study.selection_manifest(catalog, cohort.lower())
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    click.echo(manifest["manifest_sha256"])


@cli.command("qualify-study-model")
@click.argument("protocol", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--model-id", required=True, help="Qualified model ID from the study protocol.")
@click.option(
    "--model-path",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    required=True,
    help="Local model snapshot directory to hash and qualify.",
)
@click.option("--output", type=click.Path(dir_okay=False, path_type=Path), required=True)
def qualify_study_model(
    protocol: Path,
    model_id: str,
    model_path: Path,
    output: Path,
) -> None:
    """Hash all indexed model artifacts and write a qualification manifest."""
    from matric_eval.studies import StudyProtocol, build_model_qualification

    try:
        study = StudyProtocol.from_yaml(protocol)
        qualification = build_model_qualification(study, model_id, model_path)
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(qualification, indent=2) + "\n", encoding="utf-8")
    click.echo(qualification["qualification_sha256"])


@cli.command("run-study-offline-batch")
@click.argument("protocol", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.argument("requests", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--model-id", required=True, help="Qualified model ID from the study protocol.")
@click.option(
    "--model-path",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    required=True,
    help="Local qualified model snapshot directory.",
)
@click.option(
    "--model-qualification",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    required=True,
    help="JSON manifest of the exact local model artifacts and their SHA-256 values.",
)
@click.option(
    "--chat-template",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    required=True,
    help="Common chat template pinned by the study protocol.",
)
@click.option(
    "--gpu-lease-receipt",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    required=True,
    help="GPU broker lease receipt retained with the run evidence.",
)
@click.option("--output", type=click.Path(dir_okay=False, path_type=Path), required=True)
def run_study_offline_batch(
    protocol: Path,
    manifest: Path,
    requests: Path,
    model_id: str,
    model_path: Path,
    model_qualification: Path,
    chat_template: Path,
    gpu_lease_receipt: Path,
    output: Path,
) -> None:
    """Run one manifest-locked model cohort through offline vLLM.

    Batch invariance follows the protocol's ``model_server.batch_invariance``
    declaration; the study protocol pins it false, and the runtime strips
    ``VLLM_BATCH_INVARIANT`` so no ambient setting can override the declaration.
    Completions are therefore not reproducible across process instances even with
    identical per-sample seeds; compare models statistically over the sample set.
    """
    from matric_eval.studies import run_offline_batch

    try:
        summary = run_offline_batch(
            protocol_path=protocol,
            manifest_path=manifest,
            requests_path=requests,
            model_id=model_id,
            model_path=model_path,
            model_qualification_path=model_qualification,
            chat_template_path=chat_template,
            lease_receipt_path=gpu_lease_receipt,
            output_path=output,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(summary, indent=2))


@cli.command("recommend")
@click.option(
    "--results-dir",
    type=click.Path(exists=True, path_type=Path),
    required=True,
    help="Directory containing evaluation results",
)
@click.option(
    "--output",
    type=click.Path(path_type=Path),
    help="Output file for recommendations (default: stdout)",
)
@click.option(
    "--output-format",
    type=click.Choice(["json", "model-categories"], case_sensitive=False),
    default="json",
    help="Output format (default: json)",
)
@click.option(
    "--min-score",
    type=float,
    default=None,
    help="Minimum score to recommend a model (requires explicit policy)",
)
@click.option(
    "--capability-policy",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Versioned comparison scope and complete capability aggregation policies.",
)
def recommend(
    results_dir: Path,
    output: Optional[Path],
    output_format: str,
    min_score: float | None,
    capability_policy: Path | None,
):
    """
    Generate model recommendations from evaluation results.

    Analyzes evaluation results and generates recommendations for which
    models to use for different capabilities (code generation, math, etc.).

    Examples:

        # Generate recommendations from results directory
        matric-eval recommend --results-dir results/run-2024-01-20T10-30-00

        # Output to file
        matric-eval recommend --results-dir results/latest --output recommendations.json

        # Rank only under an explicit complete capability/comparison policy
        matric-eval recommend --results-dir results/latest --capability-policy policy.json
    """
    from matric_eval.results.consumer import read_consumer_result, strict_json
    from matric_eval.results.ranking import RecommendationPolicy, recommend_consumers

    try:
        policy = (
            RecommendationPolicy.model_validate(strict_json(capability_policy.read_text()))
            if capability_policy
            else None
        )
        if min_score is not None:
            if policy is None:
                raise ValueError("score threshold requires a declared capability policy")
            policy.minimum_score = min_score
        summary = results_dir / "summary.json"
        files = [summary] if summary.exists() else sorted(results_dir.glob("*.json"))
        sources = [read_consumer_result(path.read_bytes().decode("utf-8")) for path in files]
        report = recommend_consumers(sources, policy)
        if output_format == "model-categories":
            raise ValueError("model_categories_projection_unrepresentable")
        payload = json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2)
        if output:
            output.write_text(payload + "\n")
        click.echo(payload)
    except (ValueError, OSError, UnicodeError):
        raise click.ClickException("recommendation_ingress_or_projection_refused") from None


@cli.command("list-providers")
@click.option(
    "--check-availability",
    is_flag=True,
    help="Check if each provider is reachable",
)
@click.option(
    "--output-format",
    type=click.Choice(["table", "json"], case_sensitive=False),
    default="table",
    help="Output format (default: table)",
)
def list_providers_cmd(check_availability: bool, output_format: str):
    """
    List available inference providers.

    Examples:

        # List all providers
        matric-eval list-providers

        # Check which providers are reachable
        matric-eval list-providers --check-availability
    """
    provider_names = list_providers()

    if output_format == "json":
        providers_info = []
        for name in provider_names:
            info: dict[str, Any] = {"name": name}
            try:
                p = get_provider(name)
                info["display_name"] = p.display_name
                if check_availability:
                    info["available"] = p.is_available()
            except Exception:
                info["display_name"] = name
                if check_availability:
                    info["available"] = False
            providers_info.append(info)
        console.print(json.dumps(providers_info, indent=2))
    else:
        console.print("\n[bold]Available providers:[/bold]\n")

        table = Table(show_header=True, header_style="bold cyan")
        table.add_column("Provider", style="cyan")
        table.add_column("Display Name")
        if check_availability:
            table.add_column("Status", justify="center")

        for name in provider_names:
            try:
                p = get_provider(name)
                display = p.display_name
                if check_availability:
                    available = p.is_available()
                    status = "[green]available[/green]" if available else "[dim]unavailable[/dim]"
                    table.add_row(name, display, status)
                else:
                    table.add_row(name, display)
            except Exception:
                if check_availability:
                    table.add_row(name, name, "[red]error[/red]")
                else:
                    table.add_row(name, name)

        console.print(table)
        console.print(f"\n[dim]Total: {len(provider_names)} providers[/dim]")


def _run_matrix_evaluation(
    matrix: Any,
    output: Path,
    output_format: str,
    thinking: str,
    default_tier: str,
    result_format: str = "legacy",
) -> None:
    """Run evaluation from a matrix configuration."""
    logger = get_cli_logger()
    runs = matrix.get_runs()
    tier = matrix.tier or default_tier

    if not runs:
        error_console.print("[red]Error:[/red] Evaluation matrix produced no runs.")
        sys.exit(1)

    timestamp = datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
    output_dir = output / f"run-{timestamp}"
    output_dir.mkdir(parents=True, exist_ok=True)

    if output_format != "json":
        console.print(f"\n[bold]MATRIC-EVAL MATRIX RUN - {tier.upper()} tier[/bold]")
        console.print(f"Runs: {len(runs)}")
        console.print(f"Output: {output_dir}\n")

    all_results = []

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
        TimeElapsedColumn(),
        console=console if output_format != "json" else None,
        disable=output_format == "json",
    ) as progress:
        task = progress.add_task(f"Running {len(runs)} evaluations...", total=len(runs))

        for run_index, run_spec in enumerate(runs):
            model_name = run_spec["model"]
            provider_name = run_spec["provider"]
            benchmark_name = run_spec.get("benchmark")
            model_spec = run_spec.get("model_spec")
            if model_spec:
                runtime_spec = model_spec["runtime"]
                thinking_mode = runtime_spec["reasoning_mode"]
                eval_kwargs = dict(runtime_spec["sampler"])
                eval_kwargs["metadata"] = {
                    "matrix_schema_version": "2",
                    "model_spec": model_spec,
                }
            else:
                thinking_mode = thinking
                eval_kwargs = None

            if output_format == "json":
                eval_kwargs = {**(eval_kwargs or {}), "display": "none"}

            set_context(model=model_name)

            if output_format != "json":
                progress.update(task, description=f"{model_name} on {provider_name}...")

            try:
                provider = get_provider(provider_name)
                benchmarks = [benchmark_name] if benchmark_name else None

                result = run_evaluation(
                    model=model_name,
                    tier=tier,
                    benchmarks=benchmarks,
                    output_dir=output_dir,
                    thinking_mode=thinking_mode,
                    provider=provider,
                    eval_kwargs=eval_kwargs,
                    **cast(
                        dict[str, Any],
                        {"result_format": result_format} if result_format != "legacy" else {},
                    ),
                )
                if result_format == "v2":
                    all_results.append(result)
                    progress.advance(task)
                    continue
                result["provider"] = provider_name
                if "model_id" in run_spec:
                    result["model_id"] = run_spec["model_id"]
                if "model_spec" in run_spec:
                    result["model_spec"] = run_spec["model_spec"]
                all_results.append(result)
            except Exception as e:
                logger.error(
                    "Matrix run failed",
                    extra={
                        "model": model_name,
                        "provider": provider_name,
                        "error": "result_projection_unavailable"
                        if result_format == "v2"
                        else str(e),
                    },
                )
                failed_result = {
                    "model": model_name,
                    "provider": provider_name,
                    "tier": tier,
                    "status": "error",
                    "error": str(e),
                }
                if "model_id" in run_spec:
                    failed_result["model_id"] = run_spec["model_id"]
                if "model_spec" in run_spec:
                    failed_result["model_spec"] = run_spec["model_spec"]
                if result_format == "v2":
                    from matric_eval.results.consumer import ConsumerFailure

                    failed_result = ConsumerFailure(
                        run_id=f"{output_dir.name}/matrix-{run_index}",
                        model_id=model_name,
                        execution="unknown",
                        reason="result_projection_unavailable",
                    ).model_dump()
                all_results.append(failed_result)

            progress.advance(task)

    if result_format == "v2":
        _emit_versioned_results(all_results, output_dir, output_format)
        return

    # Save summary
    summary = {
        "schema_version": "2" if matrix.schema_version == "2" else "1",
        "timestamp": timestamp,
        "tier": tier,
        "matrix_runs": len(runs),
        "results": all_results,
    }
    summary_file = output_dir / "summary.json"
    summary_file.write_text(json.dumps(summary, indent=2))

    if output_format == "json":
        click.echo(json.dumps(summary, indent=2, allow_nan=False))
    else:
        console.print("\n[bold]MATRIX RESULTS[/bold]\n")

        table = Table(show_header=True, header_style="bold cyan")
        table.add_column("Model", style="cyan")
        table.add_column("Provider")
        table.add_column("Score", justify="right")
        table.add_column("Status", justify="center")

        for result in sorted(
            all_results,
            key=lambda x: (
                float(x["overall_score"]) if x.get("overall_score") is not None else float("-inf")
            ),
            reverse=True,
        ):
            score = result.get("overall_score")
            status = "[green]OK[/green]" if result.get("status") == "success" else "[red]ERR[/red]"
            model_display = result["model"].replace("ollama/", "").replace("openai/", "")
            table.add_row(
                model_display,
                result.get("provider", "?"),
                f"{score:.1%}" if score is not None else "unavailable",
                status,
            )

        console.print(table)
        console.print(f"\n[dim]Results saved to: {output_dir}[/dim]")


@cli.command("overlap-diagnostics")
@click.argument("input_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "--artifact",
    is_flag=True,
    help="Read a current or legacy diagnostic artifact instead of text pairs.",
)
@click.option("--output", type=click.Path(dir_okay=False, path_type=Path))
def overlap_diagnostics(input_file: Path, artifact: bool, output: Path | None) -> None:
    """Report local text overlap with unknown training exposure and unchanged raw scores.

    INPUT_FILE contains JSON outputs/references arrays and optional method/data
    parameters. --artifact preserves legacy evidence in an explicitly excluded series.
    """
    from matric_eval.contamination import check_overlap, read_diagnostic, write_diagnostic
    from matric_eval.contamination.diagnostics import strict_json

    try:
        payload = input_file.read_text(encoding="utf-8")
        if artifact:
            report = read_diagnostic(payload)
        else:
            values = strict_json(payload)
            if not isinstance(values, dict):
                raise ValueError("input must be a JSON object")
            report = check_overlap(**values)
        rendered = write_diagnostic(report)
        if output is not None:
            if output.resolve() == input_file.resolve():
                raise ValueError("output must not overwrite source evidence")
            output.write_text(rendered + "\n", encoding="utf-8")
        else:
            click.echo(rendered)
    except (ValueError, TypeError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc


@cli.command("assess-judge-calibration")
@click.argument("calibration_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.argument("policy_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.argument("assessment_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "--current-snapshot",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
)
@click.option("--human-review", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--output", type=click.Path(dir_okay=False, path_type=Path))
def assess_judge_calibration(
    calibration_file: Path,
    policy_file: Path,
    assessment_file: Path,
    current_snapshot: Path,
    human_review: Path | None,
    output: Path | None,
) -> None:
    """Assess frozen judge evidence; qualification requires a domain review receipt."""
    from pydantic import ValidationError

    from matric_eval.contamination.diagnostics import strict_json
    from matric_eval.scorers.calibration import (
        Assessment,
        CalibrationSet,
        JudgeSnapshot,
        QualificationPolicy,
        assess_calibration,
    )

    try:
        report = assess_calibration(
            CalibrationSet.model_validate(strict_json(calibration_file.read_text())),
            QualificationPolicy.model_validate(strict_json(policy_file.read_text())),
            Assessment.model_validate(strict_json(assessment_file.read_text())),
            current_snapshot=JudgeSnapshot.model_validate(
                strict_json(current_snapshot.read_text())
            ),
            review_path=human_review,
        )
        rendered = json.dumps(report, allow_nan=False, sort_keys=True)
        if output is None:
            click.echo(rendered)
        else:
            with output.open("x", encoding="utf-8") as stream:
                stream.write(rendered + "\n")
    except ValidationError as exc:
        raise click.ClickException("Calibration schema validation failed") from exc
    except (ValueError, TypeError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc


@cli.command("export-role-sft")
@click.argument("vault_path", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.argument("request_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--output", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--dry-run", is_flag=True, help="Record role decisions without materializing data.")
def export_role_sft(
    vault_path: Path, request_file: Path, output: Path | None, dry_run: bool
) -> None:
    """Export explicitly permitted synthetic SFT rows from a private source vault."""
    from matric_eval.contamination.diagnostics import strict_json
    from matric_eval.data.access import SourceVault
    from matric_eval.data.exports import dry_run as plan_request
    from matric_eval.data.exports import export_sft
    from matric_eval.data.role_ledger import RoleLedger
    from matric_eval.data.roles import ExportRequest, canonical

    vault = None
    ledger = None
    try:
        if not dry_run and output is None:
            raise ValueError("output_required")
        request = ExportRequest.model_validate(strict_json(request_file.read_text()))
        vault = SourceVault(vault_path)
        ledger = RoleLedger(vault)
        if dry_run:
            report = plan_request(vault, ledger, request)
        else:
            assert output is not None
            report = export_sft(vault, ledger, request, output)
        click.echo(canonical(report).decode())
    except (ValueError, TypeError, OSError) as exc:
        raise click.ClickException("Role export failed; inspect the private role ledger") from exc
    finally:
        if ledger is not None:
            ledger.close()
        if vault is not None:
            vault.close()


@cli.command("record-role-use")
@click.argument("vault_path", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.argument("record_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "--kind",
    required=True,
    type=click.Choice(["checkpoint", "use", "selection", "withdrawal", "untouched"]),
)
def record_role_use(vault_path: Path, record_file: Path, kind: str) -> None:
    """Record checkpoint lineage, disclosure or withdrawal without exposing source text."""
    from matric_eval.contamination.diagnostics import strict_json
    from matric_eval.data.access import SourceVault
    from matric_eval.data.role_ledger import RoleLedger
    from matric_eval.data.roles import Checkpoint, UseRecord, canonical

    vault = None
    ledger = None
    try:
        record = strict_json(record_file.read_text())
        if not isinstance(record, dict):
            raise ValueError("record_object_required")
        vault = SourceVault(vault_path)
        ledger = RoleLedger(vault)
        report = {"status": "recorded"}
        if kind == "checkpoint":
            ledger.checkpoint(Checkpoint.model_validate(record))
        elif kind == "use":
            ledger.record_use(UseRecord.model_validate(record))
        elif kind == "selection":
            ledger.disclose(**record)
        elif kind == "withdrawal":
            ledger.withdraw(**record)
        else:
            report = ledger.untouched(**record)
        click.echo(canonical(report).decode())
    except (ValueError, TypeError, OSError) as exc:
        raise click.ClickException("Role use failed; inspect the private role ledger") from exc
    finally:
        if ledger is not None:
            ledger.close()
        if vault is not None:
            vault.close()


def main() -> None:
    """Entry point for the CLI."""
    cli()


@cli.command("read-result")
@click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def read_result_command(source: Path) -> None:
    """Read a supported artifact through strict migration validation."""
    from matric_eval.results.consumer import read_consumer_result, write_consumer_result

    try:
        result = read_consumer_result(source.read_bytes().decode("utf-8"))
        click.echo(write_consumer_result(result))
    except (ValueError, OSError, UnicodeError):
        raise click.ClickException("consumer_result_invalid") from None


@cli.command("convert-result")
@click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--output", required=True, type=click.Path(path_type=Path))
def convert_result_command(source: Path, output: Path) -> None:
    """Preserve a legacy artifact in a new deterministic versioned import."""
    from matric_eval.results.consumer import convert_legacy_artifact, write_consumer_result

    try:
        result = convert_legacy_artifact(source, output)
        click.echo(write_consumer_result(result))
    except (ValueError, OSError, UnicodeError):
        raise click.ClickException(
            "conversion_refused; source and output must be distinct and output new"
        ) from None


@cli.command("trend-import")
@click.argument("source", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--database", required=True, type=click.Path(path_type=Path))
def trend_import_command(source: Path, database: Path) -> None:
    """Import immutable v2 named measurements; never rewrite legacy trend rows."""
    from matric_eval.trends.consumer_store import ConsumerTrendStore

    store = ConsumerTrendStore(database)
    try:
        digest = store.ingest(source.read_bytes().decode("utf-8"))
        click.echo(json.dumps({"status": "imported", "source_sha256": digest}))
    except (ValueError, OSError, UnicodeError):
        raise click.ClickException("trend_import_refused") from None
    finally:
        store.close()


@cli.command("trend-series")
@click.option("--database", required=True, type=click.Path(exists=True, path_type=Path))
@click.option("--model", required=True)
@click.option("--benchmark", required=True)
@click.option("--metric", required=True)
@click.option("--comparison-sha256", required=True)
@click.option(
    "--allow-model-change",
    is_flag=True,
    help="Compare declared measurement scopes without claiming unchanged model weights.",
)
def trend_series_command(
    database: Path,
    model: str,
    benchmark: str,
    metric: str,
    comparison_sha256: str,
    allow_model_change: bool,
) -> None:
    from matric_eval.trends.consumer_store import ConsumerTrendStore

    store = ConsumerTrendStore(database)
    try:
        click.echo(
            json.dumps(
                store.comparable_series(
                    model,
                    benchmark,
                    metric,
                    comparison_sha256,
                    require_unchanged_model=not allow_model_change,
                ),
                allow_nan=False,
            )
        )
    except ValueError:
        raise click.ClickException("trend_series_refused") from None
    finally:
        store.close()


cli.add_command(datasets)
cli.add_command(study_run)


if __name__ == "__main__":
    main()

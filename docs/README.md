# matric-eval Documentation

Comprehensive documentation for the matric-eval model evaluation framework.

Runnable study specifications are under [`../examples`](../examples/README.md).
Preregistered research studies with frozen sampling and reporting contracts are under
[`../studies`](../studies/README.md).

## Quick Links

- [CLI Reference](cli.md) - Current commands, arguments, and options
- [Consumer Migration](development/consumer-migration.md) - Strict result readers, nullable rankings, immutable history and rollback

- [Architecture Overview](architecture/overview.md) - System design and component structure
- [Roadmap](development/roadmap.md) - Current support, release gates, and live milestones
- [Delivery Plan](development/planning.md) - Ordered 0.2.0 work and acceptance gates
- [Traceability Matrix](requirements/traceability-matrix.md) - Living requirement-to-evidence mapping
- [Operational Validation](validation/operational-validation-v1.md) - Pinned scorer and reliability evidence
- [Testing Guide](testing/contributing.md) - How to run and write tests

## Documentation Structure

### Architecture

Technical design documentation and architectural decisions.

- [**Overview (SAD)**](architecture/overview.md) - Software Architecture Document
- **Decisions (ADRs)**
  - [ADR-001: Python Core with Bindings](architecture/decisions/ADR-001-python-core-with-bindings.md)
  - [ADR-002: Inspect AI Framework](architecture/decisions/ADR-002-inspect-ai-framework.md)
  - [ADR-003: JSONL Test Format](architecture/decisions/ADR-003-jsonl-test-format.md)
  - [ADR-004: Tiered Evaluation](architecture/decisions/ADR-004-tiered-evaluation.md)
  - [ADR-005: Checkpoint/Resume Design](architecture/decisions/ADR-005-checkpoint-resume-design.md)

### Requirements

Current traceability plus the archived v0.1 requirements baseline.

- [**Vision**](requirements/vision.md) - Archived v0.1 project vision and business case
- [**Supplementary Requirements**](requirements/supplementary-requirements.md) - Archived v0.1 non-functional requirements baseline
- [**Traceability Matrix**](requirements/traceability-matrix.md) - Requirements to implementation mapping
- **Use Cases**
  - [UC001: Run Benchmark](requirements/use-cases/use-case-UC001-run-benchmark.md)
  - [UC002: Checkpoint/Resume](requirements/use-cases/use-case-UC002-checkpoint-resume.md)
  - [UC003: Custom Tests](requirements/use-cases/use-case-UC003-custom-tests.md)
  - [UC004: Model Recommendation](requirements/use-cases/use-case-UC004-model-recommendation.md)
  - [UC005: CI/CD Integration](requirements/use-cases/use-case-UC005-cicd-integration.md)

### Testing

Test strategy, plans, and contribution guidelines.

- [**Strategy**](testing/strategy.md) - Implemented verification gates and semantic traceability
- [**Profiles and Skips**](testing/profiles.md) - Finite Python/runtime support and accountable evidence gaps
- [**Contributing**](testing/contributing.md) - How to write and run tests
- [**A100 Execution**](testing/a100-execution.md) - Required host, storage, preflight, and matched-run policy
- [**AIWG Agent Pipelines**](testing/agentic-pipelines.md) - Registry-derived platform coverage, bounds, evidence, and operations
- [**Qwen3.8 27B Intervention Study**](../studies/qwen38-obliteration-2026-09/README.md) - Preregistered source/E03/Pliny comparison
- **Test Plans**
  - [Unit Tests](testing/plans/unit.md)
  - [Integration Tests](testing/plans/integration.md)

### Deployment

CI/CD and release documentation.

- [**CI/CD Pipeline**](deployment/cicd-pipeline.md) - Gitea Actions workflow
- [**Release Notes Template**](deployment/release-notes-template.md) - Release documentation format
- [**0.2.0 Release Notes**](releases/0.2.0.md) - Compatibility, installation, limits, and evidence

### Development

Planning and implementation guides.

- [**Planning**](development/planning.md) - Current 0.2.0 delivery sequence and gates
- [**Roadmap**](development/roadmap.md) - Supported capabilities and live milestones
- [**Checkpoint/Resume**](development/checkpoint-resume.md) - Implementation details for fault tolerance
- [**Session Init**](development/session-init.md) - Development session initialization
- [**Operator Deployments**](development/operator-deployments.md) - Updating deployments on hosts without git credentials

### Research

Background research and academic references.

- [**Citable Claims Index**](research/citable-claims-index.md) - Referenced research papers
- [**Research Gap Analysis**](research/research-gap-analysis.md) - Areas for improvement
- [**Self-Evaluation Research**](research/self-evaluation-research-based.md) - LLM self-evaluation approaches

### Benchmark Protocols

- [**Reproducibility and Freshness**](benchmarks/reproducibility.md) - Version and source policy
- [**Reusable Public Datasets**](data/public-datasets.md) - 30 sources, lossless records and reproducible mixtures
- [**OBLITERATUS Prompt Sources**](data/obliteratus-prompts.md) - Provenance-preserving safety and capability source preparation
- [**OBLITERATUS Adversarial Benchmarks**](benchmarks/obliteratus-adversarial.md) - Full 842-prompt adversarial set and matched controls
- [**BT6 Custom Protocol Recovery**](data/bt6-custom-protocols.md) - Pinned OOD/tier/straggler/nested-stage and MMLU-Pro presets
- [**Public Math and Reasoning Protocols**](benchmarks/math-reasoning.md) - AIME 8K/16K, MATH, BBH, GPQA Diamond, and BT6 MMLU-Pro presets
- [**Custom Scoreboard Artifact Gap**](benchmarks/custom-scoreboard-gap-2026-12-03.md) - Recovered protocols and remaining pairwise/manual evidence gaps
- [**2026-09-05 Dataset Freshness Review**](benchmarks/freshness-review-2026-09-05.md) - Source-tip audit and new agentic/AGI lanes
- [**2026-12-03 Dataset Freshness Review**](benchmarks/freshness-review-2026-12-03.md) - December pin refresh, V2 protocol separation, and byte-level verification
- [**Wave 1 Protocols**](benchmarks/wave1-protocols.md) - Initial expansion decisions
- [**Wave 2 Protocols**](benchmarks/wave2-protocols.md) - Successor and security benchmarks
- [**Wave 3 Protocols**](benchmarks/wave3-protocols.md) - Long-context and memory benchmarks
- [**Agentic Runner Setup**](benchmarks/agentic-runners.md) - Isolated official BFCL, tau3, and SWE-bench-Live environments

## Getting Started

1. Check the [Roadmap](development/roadmap.md) for current support and release status
2. Review the [Architecture Overview](architecture/overview.md) for system design
3. Use the [Traceability Matrix](requirements/traceability-matrix.md) for current evidence
4. See [Testing Guide](testing/contributing.md) for development workflow

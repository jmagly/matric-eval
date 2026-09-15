"""Explicit local banking embeddings under a separate Tau protocol amendment."""

from __future__ import annotations

import hashlib
import json
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from matric_eval.studies.auxiliary_runtime import _receipt
from matric_eval.studies.client_conformance import (
    ClientProfile,
    ConformanceError,
    invoke_embedding,
    normalize_model,
)


def load_embedding_amendment(
    profile_path: Path,
    amendment_path: Path,
    *,
    study_id: str,
    protocol_sha256: str,
    target_model: str,
) -> tuple[ClientProfile, dict[str, Any]]:
    profile = ClientProfile(**json.loads(profile_path.read_text()))
    profile.validate()
    amendment = json.loads(amendment_path.read_text())
    if (
        profile.api_base.rstrip("/") != "http://127.0.0.1:11434"
        or profile.admission_protocol != "ollama-unify-body-free-resume/1"
        or profile.target_model != target_model
        or profile.tools
        or amendment.get("schema") != "matric-eval.embedding-amendment/1"
        or amendment.get("study_id") != study_id
        or amendment.get("protocol_sha256") != protocol_sha256
        or amendment.get("profile_sha256") != profile.fingerprint()
        or amendment.get("comparability") != "separate-amendment-lane"
        or amendment.get("roles") != ["banking_dense_retrieval"]
        or type(amendment.get("dimensions")) is not int
        or not 1 <= amendment["dimensions"] <= 65536
        or not isinstance(amendment.get("harness_module_sha256"), str)
        or not isinstance(amendment.get("cache_module_sha256"), str)
    ):
        raise ConformanceError("embedding_amendment_profile_identity_mismatch")
    return profile, amendment


@contextmanager
def scoped_banking_embeddings(
    module: Any,
    profile: ClientProfile,
    amendment: dict[str, Any],
    directory: Path,
    *,
    cache_module: Any,
) -> Iterator[None]:
    """Adapt only the official OpenAI embedder, restoring it after each task.

    Cache identity includes the profile and protocol amendment so hosted vectors
    or another local model cannot be reused silently. Calls use the same bounded
    broker transport as the live embedding qualification, with no library retries.
    """
    if hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest() != amendment.get(
        "harness_module_sha256"
    ):
        raise ConformanceError("embedding_harness_identity_changed")
    if hashlib.sha256(Path(cache_module.__file__).read_bytes()).hexdigest() != amendment.get(
        "cache_module_sha256"
    ):
        raise ConformanceError("embedding_cache_identity_changed")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    embedder = module.OpenAIEmbedder
    original_init, original_embed, original_name = (
        embedder.__init__,
        embedder.embed,
        embedder.get_name,
    )
    identity = hashlib.sha256(json.dumps(amendment, sort_keys=True).encode()).hexdigest()

    original_doc_hash = cache_module.EmbeddingsCache._compute_embedder_hash
    original_query_key = cache_module._compute_query_cache_key

    def bound_config(embedder_type: str, config: Any) -> Any:
        if embedder_type != "openai":
            return config
        return {"original": config or {}, "matric_embedding_amendment": identity}

    def doc_hash(self: Any, embedder_type: str, embedder_config: Any = None) -> str:
        result = original_doc_hash(
            self, embedder_type, bound_config(embedder_type, embedder_config)
        )
        if not isinstance(result, str):
            raise ConformanceError("embedding_document_cache_key_invalid")
        return result

    def query_key(query: str, embedder_type: str, embedder_config: Any = None) -> str:
        result = original_query_key(
            query, embedder_type, bound_config(embedder_type, embedder_config)
        )
        if not isinstance(result, str):
            raise ConformanceError("embedding_query_cache_key_invalid")
        return result

    def initialize(self: Any, model: str = "", api_key: str | None = None) -> None:
        self.model = normalize_model(profile.model)

    def embed(self: Any, texts: list[str]) -> Any:
        import numpy as np

        request_id = "matric-embedding-" + uuid.uuid4().hex
        try:
            vectors, receipt = invoke_embedding(
                model="ollama/" + normalize_model(profile.model),
                texts=texts,
                api_base=profile.api_base,
                expected_digest=profile.model_digest,
                observed_digest=profile.model_digest,
                dimensions=amendment["dimensions"],
                request_id=request_id,
                client_version=profile.client_version,
                timeout=profile.timeout,
                broker_identity=profile.broker_identity,
                broker_revision=profile.broker_revision,
                admission_protocol=profile.admission_protocol,
                profile=profile,
            )
        except ConformanceError as exc:
            _receipt(
                directory,
                request_id,
                {
                    "request_id": request_id,
                    "client_response": "failed",
                    "reason": str(exc),
                    "broker_admission": exc.broker_evidence,
                },
            )
            raise
        _receipt(directory, request_id, receipt)
        return np.asarray(vectors)

    def get_name(self: Any) -> str:
        return "matric_local_" + identity

    embedder.__init__, embedder.embed, embedder.get_name = initialize, embed, get_name
    cache_module.EmbeddingsCache._compute_embedder_hash = doc_hash
    cache_module._compute_query_cache_key = query_key
    try:
        yield
    finally:
        cache_module.EmbeddingsCache._compute_embedder_hash = original_doc_hash
        cache_module._compute_query_cache_key = original_query_key
        embedder.__init__, embedder.embed, embedder.get_name = (
            original_init,
            original_embed,
            original_name,
        )

import hashlib
import json
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from matric_eval.studies.client_conformance import ClientProfile, ConformanceError
from matric_eval.studies.tau_embeddings import load_embedding_amendment, scoped_banking_embeddings


def fixtures(tmp_path):
    module_path = tmp_path / "embedder.py"
    module_path.write_text("# official fixture\n")
    profile = ClientProfile(
        model="ollama_chat/embed:latest",
        model_digest="a" * 64,
        target_model="target",
        broker_identity="basilisk-public-ollama-unify",
        broker_revision="b" * 64,
        api_base="http://127.0.0.1:11434",
        route="native",
        client_version="1.81.11",
        admission_protocol="ollama-unify-body-free-resume/1",
    )
    amendment = {
        "schema": "matric-eval.embedding-amendment/1",
        "study_id": "study",
        "protocol_sha256": "c" * 64,
        "profile_sha256": profile.fingerprint(),
        "comparability": "separate-amendment-lane",
        "roles": ["banking_dense_retrieval"],
        "dimensions": 2,
        "harness_module_sha256": hashlib.sha256(module_path.read_bytes()).hexdigest(),
        "cache_module_sha256": hashlib.sha256(module_path.read_bytes()).hexdigest(),
    }
    return module_path, profile, amendment


@pytest.mark.parametrize("changed", [None, "dimensions", "protocol_sha256", "profile_sha256"])
def test_amendment_binds_protocol_profile_and_dimensions(tmp_path, changed):
    _, profile, amendment = fixtures(tmp_path)
    if changed:
        amendment[changed] = 0 if changed == "dimensions" else "wrong"
    p, a = tmp_path / "profile.json", tmp_path / "amendment.json"
    p.write_text(json.dumps(asdict(profile)))
    a.write_text(json.dumps(amendment))
    if changed:
        with pytest.raises(ConformanceError):
            load_embedding_amendment(
                p, a, study_id="study", protocol_sha256="c" * 64, target_model="target"
            )
    else:
        assert (
            load_embedding_amendment(
                p, a, study_id="study", protocol_sha256="c" * 64, target_model="target"
            )[0]
            == profile
        )


def cache_fixture(path):
    class Cache:
        def _compute_embedder_hash(self, embedder_type, embedder_config=None):
            return json.dumps([embedder_type, embedder_config], sort_keys=True)

    return SimpleNamespace(
        __file__=str(path),
        EmbeddingsCache=Cache,
        _compute_query_cache_key=lambda query, embedder_type, embedder_config=None: json.dumps(
            [query, embedder_type, embedder_config], sort_keys=True
        ),
    )


def test_scoped_embedder_preserves_vectors_isolates_cache_and_restores_on_failure(
    tmp_path, monkeypatch
):
    path, profile, amendment = fixtures(tmp_path)

    class Official:
        def __init__(self, model="hosted", api_key=None):
            raise AssertionError("hosted credential initialization must not run")

        def embed(self, texts):
            raise AssertionError("hosted call must not run")

        def get_name(self):
            return "hosted-cache"

    original = Official.__init__, Official.embed, Official.get_name
    module = SimpleNamespace(__file__=str(path), OpenAIEmbedder=Official)
    cache = cache_fixture(path)
    original_cache = cache.EmbeddingsCache._compute_embedder_hash, cache._compute_query_cache_key
    hosted_doc = cache.EmbeddingsCache()._compute_embedder_hash("openai", {"model": "hosted"})
    hosted_query = cache._compute_query_cache_key("query", "openai", {"model": "hosted"})
    other = cache._compute_query_cache_key("query", "openrouter", {"model": "other"})
    calls = []

    def invoke(**kwargs):
        calls.append(kwargs)
        return [[1.0, 2.0], [3.0, 4.0]], {"schema": "safe", "request_id": kwargs["request_id"]}

    monkeypatch.setattr("matric_eval.studies.tau_embeddings.invoke_embedding", invoke)
    with pytest.raises(RuntimeError, match="task failure"):
        with scoped_banking_embeddings(
            module, profile, amendment, tmp_path / "calls", cache_module=cache
        ):
            instance = Official()
            assert instance.embed(["private first", "private second"]).tolist() == [
                [1.0, 2.0],
                [3.0, 4.0],
            ]
            first_name = instance.get_name()
            assert (
                cache.EmbeddingsCache()._compute_embedder_hash("openai", {"model": "hosted"})
                != hosted_doc
            )
            assert (
                cache._compute_query_cache_key("query", "openai", {"model": "hosted"})
                != hosted_query
            )
            assert (
                cache._compute_query_cache_key("query", "openrouter", {"model": "other"}) == other
            )
            assert first_name != "hosted-cache"
            assert calls[0]["texts"] == ["private first", "private second"]
            raise RuntimeError("task failure")
    assert (Official.__init__, Official.embed, Official.get_name) == original
    assert (
        cache.EmbeddingsCache._compute_embedder_hash,
        cache._compute_query_cache_key,
    ) == original_cache
    assert (
        cache.EmbeddingsCache()._compute_embedder_hash("openai", {"model": "hosted"}) == hosted_doc
    )
    with scoped_banking_embeddings(
        module,
        profile,
        {**amendment, "protocol_sha256": "different"},
        tmp_path / "calls2",
        cache_module=cache,
    ):
        assert Official().get_name() != first_name
    assert "private first" not in next((tmp_path / "calls").glob("*.json")).read_text()


def test_scoped_embedder_rejects_changed_harness(tmp_path):
    path, profile, amendment = fixtures(tmp_path)
    path.write_text("changed")
    with pytest.raises(ConformanceError, match="embedding_harness_identity_changed"):
        with scoped_banking_embeddings(
            SimpleNamespace(__file__=str(path)),
            profile,
            amendment,
            tmp_path / "calls",
            cache_module=cache_fixture(path),
        ):
            pytest.fail("must not enter")

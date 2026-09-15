"""Actual LiteLLM HTTP serialization, including the missing-header incident."""

from __future__ import annotations

import importlib.metadata
import json
import socket
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from matric_eval.studies.client_conformance import (
    ClientProfile,
    ConformanceError,
    bounded_external_arguments,
    client_runtime_identity,
    qualify_completion,
    validate_realized_identity,
    validate_wire,
)


def profile(base="http://127.0.0.1:1"):
    return ClientProfile(
        "ollama_chat/fixture",
        "sha256:model",
        "target",
        "fixture-broker",
        "fixture-v1",
        base,
        "native",
        "1.81.11",
    )


def test_contract_invalidates_and_rejects_unsupported_guarantees():
    p = profile()
    for changes in (
        {"client_version": "other"},
        {"broker_revision": "other"},
        {"model_digest": "other"},
        {"max_tokens": 32},
    ):
        assert replace(p, **changes).fingerprint() != p.fingerprint()
    with pytest.raises(ConformanceError, match="unsupported_openai_thinking_off"):
        replace(p, route="openai", model="openai/fixture").validate()
    with pytest.raises(ConformanceError, match="auxiliary_target"):
        replace(p, target_model="fixture").validate()
    for target in ("ollama_chat/fixture", "openai/fixture", "fixture:latest"):
        with pytest.raises(ConformanceError, match="auxiliary_target"):
            replace(p, target_model=target).validate()
    for bad in ({"num_retries": 1}, {"timeout": 0}, {"max_tokens": -1}, {"fallbacks": []}):
        with pytest.raises(ConformanceError):
            bounded_external_arguments(bad)


def test_declared_profile_identity_is_portable_but_runtime_identity_tracks_drift(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    p = profile()
    declared = p.fingerprint()
    original_runtime = client_runtime_identity()
    original_realized = p.realized_fingerprint(original_runtime)

    monkeypatch.setattr(
        "matric_eval.studies.client_conformance.platform.python_version", lambda: "99.1"
    )
    monkeypatch.setattr(
        "matric_eval.studies.client_conformance._adapter_hashes",
        lambda: {"client_conformance": "changed"},
    )
    changed_runtime = client_runtime_identity()

    assert p.fingerprint() == declared
    assert changed_runtime != original_runtime
    assert p.realized_fingerprint(changed_runtime) != original_realized
    assert p.realized_fingerprint(original_runtime) == original_realized


def test_realized_identity_validation_fails_closed_with_specific_diagnostics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    p = profile()
    runtime = client_runtime_identity()
    assert validate_realized_identity(p, runtime, p.realized_fingerprint(runtime)) == runtime
    with pytest.raises(ConformanceError, match="identity_malformed"):
        validate_realized_identity(p, {}, p.realized_fingerprint(runtime))
    with pytest.raises(ConformanceError, match="binding_mismatch"):
        validate_realized_identity(p, runtime, "wrong")
    monkeypatch.setattr(
        "matric_eval.studies.client_conformance.client_runtime_identity",
        lambda: {**runtime, "python_version": "changed"},
    )
    with pytest.raises(ConformanceError, match="identity_changed"):
        validate_realized_identity(p, runtime, p.realized_fingerprint(runtime))


@pytest.mark.parametrize(
    "scenario",
    [
        "ok",
        "missing_header",
        "lost_ack",
        "timeout",
        "admission",
        "reasoning",
        "empty",
        "tools",
        "wrong_model",
        "wrong_tool",
        "invalid_arguments",
    ],
)
def test_actual_litellm_serialization(scenario):
    pytest.importorskip("litellm")
    calls = []
    failures = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(self.headers.get("X-Request-ID"))
            try:
                validate_wire(p, self.path, dict(self.headers), body)
            except ConformanceError as exc:
                failures.append(str(exc))
            if scenario == "timeout":
                time.sleep(0.2)
                self.connection.close()
                return
            if scenario == "lost_ack":
                self.connection.shutdown(socket.SHUT_RDWR)
                self.connection.close()
                return
            if scenario == "admission":
                self.send_response(429)
                payload = b'{"error":"admission denied"}'
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            message = {"role": "assistant", "content": "ok"}
            if scenario == "reasoning":
                message["thinking"] = "hidden"
            if scenario == "empty":
                message["content"] = ""
            if scenario in ("tools", "wrong_tool", "invalid_arguments"):
                message["tool_calls"] = [{"function": {"name": "ping", "arguments": {}}}]
                if scenario == "wrong_tool":
                    message["tool_calls"][0]["function"]["name"] = "delete"
                if scenario == "invalid_arguments":
                    message["tool_calls"][0]["function"]["arguments"] = {"unexpected": 1}
            payload = json.dumps(
                {
                    "model": "wrong" if scenario == "wrong_model" else "fixture",
                    "created_at": "2026-09-08T00:00:00Z",
                    "message": message,
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 1,
                    "eval_count": 1,
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    p = replace(
        profile(f"http://127.0.0.1:{server.server_port}"),
        client_version=importlib.metadata.version("litellm"),
        tools=scenario in ("tools", "wrong_tool", "invalid_arguments"),
        timeout=0.05 if scenario == "timeout" else 30,
    )
    tools = (
        [
            {
                "type": "function",
                "function": {
                    "name": "ping",
                    "description": "fixture ping",
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "additionalProperties": False,
                    },
                },
            }
        ]
        if p.tools
        else None
    )
    try:
        if scenario == "missing_header":
            import litellm

            args = p.arguments("fixture-request")
            del args["headers"]["Content-Type"]
            litellm.completion(model=p.model, messages=[{"role": "user", "content": "ok"}], **args)
            assert failures == ["missing_json_content_type"]
        elif scenario in (
            "lost_ack",
            "timeout",
            "admission",
            "reasoning",
            "empty",
            "wrong_model",
            "wrong_tool",
            "invalid_arguments",
        ):
            expected = {
                "lost_ack": "transport_failure_no_replay",
                "timeout": "response_timeout_phase_unknown_no_replay",
                "admission": "admission_unconfirmed_no_replay",
                "reasoning": "thinking_off_violated",
                "empty": "empty_output",
                "wrong_model": "response_model_mismatch",
                "wrong_tool": "tool_name_or_arguments_invalid",
                "invalid_arguments": "tool_name_or_arguments_invalid",
            }[scenario]
            with pytest.raises(ConformanceError, match=expected):
                qualify_completion(
                    p, "fixture-request", [{"role": "user", "content": "ok"}], tools=tools
                )
        else:
            receipt = qualify_completion(
                p, "fixture-request", [{"role": "user", "content": "ok"}], tools=tools
            )
            assert receipt["client_response"] == "passed"
        assert calls == ["fixture-request"]
        if scenario != "missing_header":
            assert not failures
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_embedding_requires_actual_dimensions_and_identity():
    from matric_eval.studies.client_conformance import validate_embedding

    assert (
        validate_embedding([0.1, 0.2], dimensions=2, expected_digest="a", observed_digest="a")[
            "dimensions"
        ]
        == 2
    )
    for vector, digest in (([0.1], "a"), ([0.1, float("nan")], "a"), ([0.1, 0.2], "b")):
        with pytest.raises(ConformanceError):
            validate_embedding(vector, dimensions=2, expected_digest="a", observed_digest=digest)


@pytest.mark.parametrize(
    "admission_protocol", ["reject_wait_yield_resume", "ollama-unify-body-free-resume/1"]
)
def test_actual_litellm_embedding(admission_protocol):
    pytest.importorskip("litellm")
    from matric_eval.studies.client_conformance import qualify_embedding

    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, body["model"]))
            payload = b'{"embeddings":[[0.1,0.2]],"prompt_eval_count":2}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("X-Ollama-Unify-Logical-Request-Id", "embedding-fixture")
            self.send_header("X-Ollama-Unify-Request-Id", "broker-embedding-fixture")
            self.send_header("X-Ollama-Unify-Queue-Ticket", "1")
            self.send_header("X-Ollama-Unify-Lane", "fixture-lane")
            self.send_header("X-Ollama-Unify-Queue-Ms", "0")
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    kwargs = dict(
        model="ollama/fixture-embed",
        broker_identity="fixture-broker",
        broker_revision="fixture-revision",
        api_base=f"http://127.0.0.1:{server.server_port}",
        expected_digest="fixture-digest",
        observed_digest="fixture-digest",
        dimensions=2,
        request_id="embedding-fixture",
        admission_protocol=admission_protocol,
        client_version=importlib.metadata.version("litellm"),
    )
    try:
        original = qualify_embedding(**kwargs)
        assert original["measured"]["dimensions"] == 2
        if admission_protocol == "ollama-unify-body-free-resume/1":
            assert original["broker_admission"]["broker_request_id"] == "broker-embedding-fixture"
        for change in ({"broker_revision": "changed"}, {"timeout": 12.0}):
            changed = qualify_embedding(**{**kwargs, **change})
            assert changed["profile_sha256"] != original["profile_sha256"]
        with pytest.raises(ConformanceError, match="dimensions_or_values"):
            qualify_embedding(**{**kwargs, "dimensions": 3})
        with pytest.raises(ConformanceError, match="digest_mismatch"):
            qualify_embedding(**{**kwargs, "observed_digest": "changed"})
        assert requests == [("/api/embed", "fixture-embed")] * 4
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_actual_openai_route_separate_capability(monkeypatch):
    pytest.importorskip("litellm")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-not-a-credential")
    failures = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            try:
                validate_wire(p, self.path, dict(self.headers), body)
            except ConformanceError as exc:
                failures.append(str(exc))
            payload = json.dumps(
                {
                    "id": "fixture",
                    "object": "chat.completion",
                    "created": 0,
                    "model": "fixture",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "OK",
                                "reasoning_content": "hidden",
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    p = replace(
        profile(f"http://127.0.0.1:{server.server_port}/v1"),
        route="openai",
        model="openai/fixture",
        thinking=True,
        client_version=importlib.metadata.version("litellm"),
    )
    try:
        receipt = qualify_completion(p, "openai-fixture", [{"role": "user", "content": "OK"}])
        assert receipt["reasoning_present"] is True
        assert not failures
        with pytest.raises(ConformanceError, match="unsupported_openai_thinking_off"):
            qualify_completion(
                replace(p, thinking=False), "openai-fixture", [{"role": "user", "content": "OK"}]
            )
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_public_metadata_digest_is_not_execution_attestation():
    from matric_eval.studies.client_conformance import verify_public_model_metadata

    digest = "sha256:model"
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            calls.append((self.path, self.headers.get("X-Request-ID")))
            payload = json.dumps(
                {"models": [{"name": "fixture:latest", "digest": digest}]}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    p = profile(f"http://127.0.0.1:{server.server_port}")
    try:
        result = verify_public_model_metadata(p, "metadata-fixture")
        assert result["kind"] == "public_metadata_tag"
        assert result["execution_digest_binding"] == "unverified"
        digest = "sha256:changed"
        with pytest.raises(ConformanceError, match="public_metadata_model_digest_mismatch"):
            verify_public_model_metadata(p, "metadata-changed")
        assert calls == [("/api/tags", "metadata-fixture"), ("/api/tags", "metadata-changed")]
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize(
    "scenario",
    [
        "replay",
        "expired",
        "changed_ticket",
        "budget",
        "hidden_replay",
        "reasoning_response",
        "wrong_model_response",
        "empty_response",
        "unexpected_tool_response",
    ],
)
def test_actual_client_body_free_broker_resume(scenario):
    pytest.importorskip("litellm")
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            calls.append((self.path, body, dict(self.headers)))
            first = len(calls) == 1
            success = not first and (
                scenario in ("replay", "hidden_replay") or scenario.endswith("_response")
            )
            reason = "queue_admission_timeout" if first else "logical_request_expired"
            if scenario == "budget":
                reason = "logical_request_in_progress"
            payload = {
                "reason_code": reason,
                "retryable": first or scenario == "budget",
                "request_id": "broker-1",
                "logical_request_id": "resume-fixture",
                "queue_ticket": 7,
                "retry_after_ms": 0,
                "admission_retained": first,
                "resume_ttl_ms": 30000,
                "queue": {"unrelated": "must-not-retain"},
                "error": "private text",
            }
            if success:
                payload = {
                    "model": "fixture",
                    "message": {"role": "assistant", "content": "OK"},
                    "done": True,
                    "done_reason": "stop",
                    "eval_count": 1,
                    "prompt_eval_count": 1,
                    "created_at": "2026-09-08T00:00:00Z",
                }
            if success and scenario == "reasoning_response":
                payload["message"]["thinking"] = "private hidden reasoning"
            if success and scenario == "wrong_model_response":
                payload["model"] = "wrong"
            if success and scenario == "empty_response":
                payload["message"]["content"] = ""
            if success and scenario == "unexpected_tool_response":
                payload["message"]["tool_calls"] = [
                    {"function": {"name": "unrequested", "arguments": {}}}
                ]
            encoded = json.dumps(payload).encode()
            self.send_response(200 if success else 503 if first else 409)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("X-Ollama-Unify-Logical-Request-Id", "resume-fixture")
            self.send_header("X-Ollama-Unify-Request-Id", "broker-1")
            self.send_header(
                "X-Ollama-Unify-Queue-Ticket",
                "8" if scenario == "changed_ticket" and not first else "7",
            )
            self.send_header("X-Ollama-Unify-Lane", "lane-1")
            self.send_header("X-Ollama-Unify-Queue-Ms", "12")
            if success:
                self.send_header("X-Ollama-Unify-Response-Replayed", "true")
            self.end_headers()
            self.wfile.write(encoded)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    p = replace(
        profile(f"http://127.0.0.1:{server.server_port}"),
        client_version=importlib.metadata.version("litellm"),
        admission_protocol="ollama-unify-body-free-resume/1",
    )
    try:
        if scenario == "hidden_replay":
            import litellm

            def duplicate_client(**kwargs):
                litellm.completion(**kwargs)
                return litellm.completion(**kwargs)

            with pytest.raises(ConformanceError, match="unexpected_library_replay_blocked"):
                qualify_completion(
                    p,
                    "resume-fixture",
                    [{"role": "user", "content": "OK"}],
                    completion=duplicate_client,
                )
        elif scenario.endswith("_response"):
            expected = {
                "reasoning_response": "thinking_off_violated",
                "wrong_model_response": "response_model_mismatch",
                "empty_response": "empty_output",
                "unexpected_tool_response": "unexpected_tool_call",
            }[scenario]
            with pytest.raises(ConformanceError, match=expected) as caught:
                qualify_completion(p, "resume-fixture", [{"role": "user", "content": "OK"}])
            evidence = caught.value.broker_evidence
            assert evidence["logical_request_id"] == "resume-fixture"
            assert evidence["broker_request_id"] == "broker-1"
            assert evidence["queue_ticket"] == "7"
            assert evidence["lane"] == "lane-1"
            assert evidence["http_attempts"] == 2
            assert "private" not in json.dumps(evidence)
            assert "must-not-retain" not in json.dumps(evidence)
        elif scenario == "replay":
            receipt = qualify_completion(p, "resume-fixture", [{"role": "user", "content": "OK"}])
            assert receipt["broker_admission"]["http_attempts"] == 2
            assert receipt["broker_admission"]["response_replayed"] is True
            assert receipt["broker_admission"]["queue_ms_including_warmup"] == 12
            assert "private text" not in json.dumps(receipt)
            assert "must-not-retain" not in json.dumps(receipt)
        else:
            expected = {
                "expired": "broker_resume_rejected_logical_request_expired",
                "changed_ticket": "broker_correlation_changed",
                "budget": "broker_resume_budget_exhausted",
            }[scenario]
            with pytest.raises(ConformanceError, match=expected):
                qualify_completion(p, "resume-fixture", [{"role": "user", "content": "OK"}])
        assert len(calls) == (3 if scenario == "budget" else 2)
        validate_wire(p, calls[0][0], calls[0][2], json.loads(calls[0][1]))
        for path, body, headers in calls[1:]:
            lowered = {key.lower(): value for key, value in headers.items()}
            assert path == "/api/chat"
            assert body == b""
            assert lowered["x-ollama-unify-resume-request"] == "true"
            assert lowered["x-ollama-unify-logical-request-id"] == "resume-fixture"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize("selected", [True, False])
def test_public_admitted_lane_mapping(selected):
    from matric_eval.studies.broker_admission import verify_public_lane

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            assert self.path == "/.well-known/ollama-unify-gpu-negotiator"
            payload = json.dumps(
                {
                    "selected_gpu_ids": ["GPU-own"] if selected else ["GPU-other"],
                    "parallel_pool": {
                        "lanes": [
                            {
                                "id": "own",
                                "gpu_uuid": "GPU-own",
                                "kind": "managed",
                                "state": "ready",
                                "model": "fixture",
                            },
                            {"id": "unrelated", "model": "private unrelated model"},
                        ]
                    },
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    p = profile(f"http://127.0.0.1:{server.server_port}")
    evidence = {"lane": "own", "logical_request_id": "logical", "broker_request_id": "broker"}
    try:
        if selected:
            result = verify_public_lane(p, evidence)
            assert result["gpu_uuid"] == "GPU-own"
            assert "unrelated" not in json.dumps(result)
            assert result["execution_digest_binding"] == "unverified"
        else:
            with pytest.raises(ConformanceError, match="public_broker_lane_unverified"):
                verify_public_lane(p, evidence)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize("failure_stage", ["lane", "after_metadata"])
def test_canary_later_failure_preserves_admission(tmp_path, monkeypatch, failure_stage):
    import importlib.util
    import sys
    from dataclasses import asdict
    from pathlib import Path

    import matric_eval.studies.broker_admission as broker

    spec = importlib.util.spec_from_file_location(
        "qualification_cli",
        Path(__file__).resolve().parents[2] / "scripts/qualify_auxiliary_client.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    evidence = {
        "logical_request_id": "logical",
        "broker_request_id": "broker",
        "queue_ticket": "7",
        "lane": "own",
        "execution_digest_binding": "unverified",
    }
    p = replace(
        profile("http://127.0.0.1:11434"), admission_protocol="ollama-unify-body-free-resume/1"
    )
    profile_path = tmp_path / "profile.json"
    profile_path.write_text(json.dumps(asdict(p)))
    output = tmp_path / "receipt.json"
    monkeypatch.setattr(module.socket, "gethostname", lambda: "basilisk")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "qualify",
            "--profile",
            str(profile_path),
            "--receipt",
            str(output),
            "--public-broker-admission",
            "--authorized-live-canary",
        ],
    )
    monkeypatch.setattr(
        module,
        "qualify_completion",
        lambda *a, **kw: {
            "client_response": "passed",
            "broker_admission": evidence,
        },
    )

    def metadata(profile, request_id):
        if request_id.endswith("-after"):
            raise ConformanceError("public_metadata_unavailable")
        return {"kind": "public_metadata_tag", "execution_digest_binding": "unverified"}

    def lane(profile, evidence):
        if failure_stage == "lane":
            raise ConformanceError("public_broker_lane_unverified")
        return {"kind": "public_broker_lane_observation"}

    monkeypatch.setattr(module, "verify_public_model_metadata", metadata)
    monkeypatch.setattr(broker, "verify_public_lane", lane)
    with pytest.raises(SystemExit):
        module.main()
    receipt = json.loads(output.read_text())
    assert receipt["client_response"] == "failed"
    assert receipt["broker_admission"] == evidence
    assert receipt["public_model_metadata"]["before"]["kind"] == "public_metadata_tag"
    if failure_stage == "after_metadata":
        assert receipt["allocation"]["kind"] == "public_broker_lane_observation"


def test_runtime_and_canary_share_actual_wire_arguments(tmp_path):
    pytest.importorskip("litellm")
    from types import SimpleNamespace

    from matric_eval.studies.auxiliary_runtime import external_arguments, scoped_auxiliary_client

    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            payload = json.dumps(
                {
                    "model": "fixture",
                    "message": {"role": "assistant", "content": "ok"},
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 1,
                    "eval_count": 1,
                    "created_at": "2026-09-08T00:00:00Z",
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    p = replace(profile(f"http://127.0.0.1:{server.server_port}"), seed=17)
    messages = [{"role": "user", "content": "Reply OK."}]
    target_calls = []

    def target(**kwargs):
        target_calls.append(kwargs)
        return "target untouched"

    module = SimpleNamespace(completion=target)
    try:
        canary = qualify_completion(p, "canary-17", messages)
        with scoped_auxiliary_client(module, p, tmp_path, seed=17):
            result = module.completion(
                model=p.model,
                messages=messages,
                tools=None,
                tool_choice=None,
                **external_arguments(p),
            )
            assert result.choices[0].message.content == "ok"
            with pytest.raises(ConformanceError, match="arguments_mismatch"):
                module.completion(
                    model=p.model, messages=messages, **{**external_arguments(p), "num_retries": 2}
                )
            assert module.completion(model="target", messages=messages) == "target untouched"
        assert module.completion is target
        assert len(requests) == 2 and requests[0] == requests[1]
        receipts = list(tmp_path.glob("*.json"))
        assert len(receipts) == 1
        assert json.loads(receipts[0].read_text())["profile_sha256"] == canary["profile_sha256"]
        assert len(target_calls) == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_embedding_transport_does_not_capture_other_threads():
    litellm = pytest.importorskip("litellm")

    from matric_eval.studies.embedding_transport import embedding_client

    original = litellm.module_level_client
    observed = []
    with embedding_client(
        replace(profile(), admission_protocol="ollama-unify-body-free-resume/1"), "thread-scope", {}
    ):
        thread = threading.Thread(
            target=lambda: observed.append(litellm.module_level_client.post.__self__)
        )
        thread.start()
        thread.join()
        assert observed == [original]
        assert litellm.module_level_client.post.__self__ is not original
    assert litellm.module_level_client is original


def test_amendment_rejects_changed_effective_profile_before_dispatch(tmp_path):
    from dataclasses import asdict

    from matric_eval.studies.auxiliary_runtime import load_amendment

    p = replace(
        profile("http://127.0.0.1:11434"), admission_protocol="ollama-unify-body-free-resume/1"
    )
    profile_path, amendment_path = tmp_path / "profile.json", tmp_path / "amendment.json"
    profile_path.write_text(json.dumps(asdict(p)))
    amendment_path.write_text(
        json.dumps(
            {
                "schema": "matric-eval.auxiliary-amendment/1",
                "study_id": "study",
                "protocol_sha256": "a" * 64,
                "profile_sha256": p.fingerprint(),
                "comparability": "separate-amendment-lane",
                "roles": ["user_simulator", "nl_evaluator"],
            }
        )
    )
    loaded, _ = load_amendment(
        profile_path, amendment_path, study_id="study", protocol_sha256="a" * 64
    )
    assert loaded == p
    profile_path.write_text(json.dumps(asdict(replace(p, max_tokens=32))))
    with pytest.raises(ConformanceError, match="amendment_profile_identity_mismatch"):
        load_amendment(profile_path, amendment_path, study_id="study", protocol_sha256="a" * 64)


def test_live_broker_identity_changes_invalidate_without_http(monkeypatch):
    from matric_eval.studies import broker_identity

    expected = {
        "host": "basilisk",
        "source_sha256": "source-1",
        "pid": 41,
        "files": [{"path": "config", "sha256": "config-1"}],
    }
    p = replace(
        profile(broker_identity.PUBLIC),
        broker_identity="basilisk-public-ollama-unify",
        broker_revision="source-1",
        broker_runtime=expected,
    )
    monkeypatch.setattr(broker_identity, "capture_local_broker", lambda: expected)
    assert broker_identity.verify_broker_identity(p) == expected
    for changed in [
        dict(expected, source_sha256="source-2"),
        dict(expected, pid=42),
        dict(expected, files=[{"path": "config", "sha256": "config-2"}]),
        dict(expected, host="different-host"),
    ]:
        monkeypatch.setattr(
            broker_identity, "capture_local_broker", lambda changed=changed: changed
        )
        with pytest.raises(ConformanceError, match="live_broker_identity_changed"):
            broker_identity.verify_broker_identity(p)
    with pytest.raises(ConformanceError, match="binding_required"):
        qualify_completion(
            profile(broker_identity.PUBLIC),
            "missing-binding",
            [],
            completion=lambda **kw: pytest.fail("must not dispatch"),
        )


def test_official_harness_code_change_rejected_before_dispatch(tmp_path):
    import hashlib
    from types import SimpleNamespace

    from matric_eval.studies.auxiliary_runtime import scoped_auxiliary_client

    module_path = tmp_path / "official.py"
    module_path.write_text("version = 1\n")
    p = replace(
        profile(), harness_module_sha256=hashlib.sha256(module_path.read_bytes()).hexdigest()
    )

    def original(**kw):
        return None

    module = SimpleNamespace(__file__=str(module_path), completion=original)
    with scoped_auxiliary_client(module, p, tmp_path / "receipts", seed=17):
        pass
    assert module.completion is original
    module_path.write_text("version = 2\n")
    with pytest.raises(ConformanceError, match="official_harness_identity_changed"):
        with scoped_auxiliary_client(module, p, tmp_path / "receipts", seed=17):
            pytest.fail("must not enter changed harness")


@pytest.mark.parametrize("indices", [[1, 0], [0], [0, 0]])
def test_embedding_batch_requires_exact_response_indices(monkeypatch, indices):
    import importlib.metadata
    from types import SimpleNamespace

    litellm = pytest.importorskip("litellm")

    from matric_eval.studies.client_conformance import invoke_embedding

    observed = []

    def embedding(**kwargs):
        observed.append(kwargs)
        return SimpleNamespace(
            model="fixture", data=[{"index": i, "embedding": [float(i), 1.0]} for i in indices]
        )

    monkeypatch.setattr(litellm, "embedding", embedding)
    args = dict(
        model="ollama/fixture",
        texts=["first", "second"],
        api_base="http://127.0.0.1:12345",
        expected_digest="digest",
        observed_digest="digest",
        dimensions=2,
        request_id="batch-test",
        client_version=importlib.metadata.version("litellm"),
        broker_identity="fixture",
        broker_revision="fixture",
    )
    if indices == [1, 0]:
        vectors, receipt = invoke_embedding(**args)
        assert vectors == [[0.0, 1.0], [1.0, 1.0]]
        assert "first" not in json.dumps(receipt)
    else:
        with pytest.raises(ConformanceError, match="cardinality"):
            invoke_embedding(**args)
    assert len(observed) == 1
    assert observed[0]["input"] == ["first", "second"]
    assert observed[0]["num_retries"] == 0

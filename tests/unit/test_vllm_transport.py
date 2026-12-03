"""Exercise OpenAI-compatible providers against a local endpoint.

These providers must use Inspect's generic transport rather than the
OpenAI model-family heuristics, which select the responses API and the
``developer`` message role for arbitrary served model names.
"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from inspect_ai import Task, eval
from inspect_ai.dataset import Sample
from inspect_ai.solver import generate, system_message

from matric_eval.providers.base import ProviderConfig
from matric_eval.providers.chutes import ChutesProvider
from matric_eval.providers.llamacpp import LlamaCppProvider
from matric_eval.providers.vllm import VLLMProvider

pytestmark = pytest.mark.unit


@pytest.fixture
def capture_server(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "unused-openai-test-key")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append({"path": self.path, "body": body})
            if self.path != "/v1/chat/completions":
                self.send_error(400, "Unexpected endpoint")
                return
            response = {
                "id": "local-completion",
                "object": "chat.completion",
                "created": 0,
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11},
            }
            encoded = json.dumps(response).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.parametrize(
    "provider_cls",
    [VLLMProvider, ChutesProvider, LlamaCppProvider],
)
def test_openai_compatible_uses_generic_transport_and_system_role(
    capture_server, tmp_path, provider_cls
):
    base_url, requests = capture_server
    provider = provider_cls(ProviderConfig(base_url=base_url, api_key="test-key"))
    model = "served-model"
    kwargs = provider.get_eval_kwargs(model)
    assert kwargs["model_args"]["responses_api"] is False

    logs = eval(
        Task(
            dataset=[Sample(input="Return an answer.")],
            solver=[system_message("You are a helpful assistant."), generate()],
        ),
        model=provider.format_model_id(model),
        log_dir=str(tmp_path),
        log_format="json",
        display="none",
        max_tokens=16,
        max_retries=0,
        **kwargs,
    )

    assert len(logs) == 1
    assert logs[0].status == "success"
    assert len(requests) == 1
    request = requests[0]
    assert request["path"] == "/v1/chat/completions"
    body = request["body"]
    assert body["model"] == model
    roles = [message["role"] for message in body["messages"]]
    assert "system" in roles
    assert "developer" not in roles

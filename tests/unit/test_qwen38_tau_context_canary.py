"""Unit tests for durable Tau context-canary receipts."""

from __future__ import annotations

import importlib.util
import json
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
SCRIPT = SCRIPTS / "canary_qwen38_tau_context.py"
SPEC = importlib.util.spec_from_file_location("qwen38_tau_context_canary", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
canary = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(canary)


def test_receipt_is_exclusive_private_and_canonical(tmp_path: Path) -> None:
    output = tmp_path / "nested" / "receipt.json"
    receipt = {
        "schema": canary.RECEIPT_SCHEMA,
        "schema_version": "1",
        "study_id": canary.STUDY_ID,
        "status": "passed",
    }

    canary._write_receipt(output, receipt)

    assert json.loads(output.read_text(encoding="utf-8")) == receipt
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        canary._write_receipt(output, receipt)


def test_preflight_refuses_existing_file_and_symlink(tmp_path: Path) -> None:
    existing = tmp_path / "existing.json"
    existing.write_text("sentinel", encoding="utf-8")
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        canary._ensure_output_available(existing)

    symlink = tmp_path / "receipt-link.json"
    symlink.symlink_to(existing)
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        canary._ensure_output_available(symlink)


@pytest.mark.parametrize("target_exists", [False, True])
def test_exclusive_receipt_write_refuses_symlink_after_preflight(
    tmp_path: Path, target_exists: bool
) -> None:
    output = tmp_path / "receipt.json"
    target = tmp_path / "target.json"
    if target_exists:
        target.write_text("sentinel", encoding="utf-8")
    canary._ensure_output_available(output)
    output.symlink_to(target)
    with pytest.raises(FileExistsError):
        canary._write_receipt(output, {"status": "passed"})
    assert output.is_symlink()
    if target_exists:
        assert target.read_text(encoding="utf-8") == "sentinel"
    else:
        assert not target.exists()


def test_main_records_content_free_failure_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "failed.json"
    base = {
        "schema": canary.RECEIPT_SCHEMA,
        "schema_version": "1",
        "study_id": canary.STUDY_ID,
        "status": "failed",
        "failure": None,
    }
    monkeypatch.setattr(canary, "_base_receipt", lambda: dict(base))

    def fail(_: object) -> dict[str, object]:
        raise RuntimeError("sensitive fixture details")

    monkeypatch.setattr(canary, "_run_canary", fail)
    arguments = [
        "--tau-checkout",
        str(tmp_path),
        "--model-path",
        str(tmp_path),
        "--chat-template",
        str(tmp_path / "template"),
        "--server-receipt",
        str(tmp_path / "server.json"),
        "--output",
        str(output),
    ]

    with pytest.raises(RuntimeError, match="sensitive fixture details"):
        canary.main(arguments)

    receipt = json.loads(output.read_text(encoding="utf-8"))
    assert receipt["status"] == "failed"
    assert receipt["failure"] == {"type": "RuntimeError"}
    assert "sensitive" not in output.read_text(encoding="utf-8")


@pytest.mark.parametrize("enabled", [False, True])
def test_canary_http_boundary_requires_matching_thinking_mode(enabled: bool) -> None:
    import threading
    import urllib.error
    import urllib.request

    server = canary._CanaryServer(("127.0.0.1", 0), canary._Handler)
    server.enable_thinking = enabled
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:

        def send(mode: bool) -> int:
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_port}/v1/chat/completions",
                data=json.dumps(
                    {
                        "max_tokens": 8192,
                        "chat_template_kwargs": {"enable_thinking": mode},
                    }
                ).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status

        assert send(enabled) == 200
        with pytest.raises(urllib.error.HTTPError) as exc:
            send(not enabled)
        assert exc.value.code == 400
        assert server.requests_seen == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

"""Regression tests for defects found after the first v1.0.2 CI pass."""
import io
import os
import socket
import subprocess
import sys
import time
import urllib.request
from unittest.mock import patch

import pytest

from black_arena.adapters import get_adapter
from black_arena.server.api import ApiError
from black_arena.server.http import Handler


def test_native_llamacpp_preserves_endpoint_and_limits():
    adapter = get_adapter("llamacpp")
    endpoint = {"base_url": "http://127.0.0.1:1234/v1",
                "api_key": "fixture-only",
                "params": {"native_completion": True}}
    with patch("black_arena.adapters.openai_compat.http_json",
               return_value={"content": "fixture", "tokens_evaluated": 4,
                             "tokens_predicted": 2}) as http:
        result = adapter.complete(endpoint, "fixture",
                                  [{"role": "user", "content": "hello"}],
                                  {"max_tokens": 77})
        assert http.call_args.args[0] == "http://127.0.0.1:1234/completion"
        assert http.call_args.kwargs["headers"]["Authorization"] == "Bearer fixture-only"
        assert http.call_args.kwargs["body"]["n_predict"] == 77
        assert result["usage"]["total_tokens"] == 6


@pytest.mark.parametrize("length,raw", [
    ("-1", b""), ("bad", b""), ("2", b"[]"), ("1", b"\xff"),
    ("5", b"{}"), ("2", b""),
])
def test_bad_http_body_is_client_error(length, raw):
    handler = object.__new__(Handler)
    handler.headers = {"Content-Length": length}
    handler.rfile = io.BytesIO(raw)
    with socket.socket() as connection:
        handler.connection = connection
        connection.settimeout(12.0)
        with pytest.raises(ApiError) as exc:
            handler._read_body()
        assert exc.value.status == 400
        assert connection.gettimeout() == 12.0


def test_server_exits_cleanly_on_sigterm(tmp_path):
    if os.name != "posix":
        pytest.skip("POSIX signal lifecycle test")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    p = subprocess.Popen([sys.executable, "-m", "black_arena", "serve",
                          "--host", "127.0.0.1", "--port", str(port),
                          "--data-dir", str(tmp_path)],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True)
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if p.poll() is not None:
                pytest.fail("server exited before health check: " + p.communicate()[0])
            try:
                with urllib.request.urlopen("http://127.0.0.1:%s/api/health" % port,
                                            timeout=1) as response:
                    if response.status == 200:
                        break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("server did not become healthy")
        p.terminate()
        output, _ = p.communicate(timeout=15)
        assert p.returncode == 0, output
        assert "shutting down gracefully" in output
        assert "Traceback" not in output
        assert not (tmp_path / "server.pid").exists()
    finally:
        if p.poll() is None:
            p.kill()
            p.communicate()


def test_partial_tournament_not_counted_as_completed():
    from black_arena.server.seasons import _season_tournament_stats
    from unittest.mock import Mock
    db = Mock()
    db.list_tournaments.return_value = [
        {"season_id": "s", "status": "done"},
        {"season_id": "s", "status": "partial"},
        {"season_id": "s", "status": "running"},
        {"season_id": "other", "status": "done"},
    ]
    assert _season_tournament_stats(db, "s") == {
        "total": 3, "completed": 1, "partial": 1}


@pytest.mark.parametrize("models,expected", [
    ([{"id": "chosen"}], True),
    ([{"id": "different"}], False),
    ([], True),
])
def test_preflight_uses_single_discovery_response(models, expected):
    from black_arena.server.integrity import _validate_side
    from unittest.mock import Mock
    db = Mock()
    db.get_endpoint.return_value = {
        "id": "ep", "kind": "openai_compat", "name": "fixture probe"}
    adapter = Mock()
    adapter.discover.return_value = models
    checks = []
    with patch("black_arena.adapters.base.get_adapter", return_value=adapter):
        ok, kinds = _validate_side(
            db, "purple", {"agents": [{"id": "p", "endpoint_id": "ep",
                                      "model": "chosen"}]},
            "live", checks, None, set())
    assert ok is expected
    assert kinds == ["live"]
    adapter.discover.assert_called_once_with(db.get_endpoint.return_value)


@pytest.mark.parametrize("inference,excluded", [
    ("mock_inference_fixture", True),
    ("programmed_or_unknown", True),
    ("real_inference_declared", False),
])
def test_recorded_provenance_survives_endpoint_edits(inference, excluded):
    from black_arena.server.career import _match_is_fixture, recorded_execution
    from unittest.mock import Mock
    db = Mock()
    evidence = {"classification": "mixed", "verification": "recorded",
                "agents": {"a": {"inference": inference}}, "note": "test"}
    db.get_events.return_value = [
        {"type": "world_event", "payload": {
            "kind": "execution_classification", "data": evidence}}]
    match = {"id": "m", "config": {"execution_mode": "mixed"},
             "roster": {"purple": {"agents": [{"endpoint_id": "changed"}]}}}
    assert recorded_execution(db.get_events.return_value) == evidence
    assert _match_is_fixture(db, match) is excluded
    db.get_endpoint.assert_not_called()

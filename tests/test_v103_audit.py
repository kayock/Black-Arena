"""Focused post-v1.0.3 audit regressions (no real inference or external access)."""
from types import SimpleNamespace
from unittest.mock import Mock, patch
import pytest
from black_arena.adapters import get_adapter
from black_arena.adapters.base import AdapterError
from black_arena.server.seasons import current_season_id
from black_arena.server.integrity import validate_competition_config
from black_arena.server.experiments import ExperimentRunner
from black_arena.witness.recorder import apply_campaign_reputation


@pytest.mark.parametrize("kind,module,response", [
    ("openai_compat", "openai_compat", {"raw": "<html>"}),
    ("openai_compat", "openai_compat", {}),
    ("openai_compat", "openai_compat", {"data": {}}),
    ("openai_compat", "openai_compat", {"data": [42]}),
    ("openai_compat", "openai_compat", {"data": [""]}),
    ("openai_compat", "openai_compat", {"data": ["   "]}),
    ("ollama", "ollama_native", {}),
    ("ollama", "ollama_native", {"models": [42]}),
    ("ollama", "ollama_native", {"models": [{"name": 42}]}),
    ("ollama", "ollama_native", {"models": [{"name": "m", "details": "bad"}]}),
])
def test_malformed_discovery_rejected(kind, module, response):
    with patch("black_arena.adapters." + module + ".http_json", return_value=response):
        with pytest.raises(AdapterError) as exc:
            get_adapter(kind).discover({"base_url": "http://127.0.0.1:1"})
        assert exc.value.kind == "bad_response"


@pytest.mark.parametrize("response", [
    {}, {"message": []}, {"message": {"content": 42}},
    {"message": {"content": "ok"}, "eval_count": -1},
    {"message": {"content": "ok"}, "eval_count": "bad"},
    {"message": {"content": "ok"}, "prompt_eval_count": True},
])
def test_malformed_ollama_completion_rejected(response):
    with patch("black_arena.adapters.ollama_native.http_json", return_value=response):
        with pytest.raises(AdapterError) as exc:
            get_adapter("ollama").complete({"base_url": "http://127.0.0.1:1"}, "m", [])
        assert exc.value.kind == "bad_response"


def test_ambiguous_roster_is_rejected():
    db = Mock()
    db.get_scenario.return_value = {"id": "s", "definition": {"seed": 1}}
    result = validate_competition_config(db, {"execution_mode": "live", "scenario_id": "s",
        "roster": {"purple": {"roster_id": "saved", "agents": [{"id": "a"}]}}})
    assert not result["ready"]
    assert any("not both" in c["detail"] for c in result["checks"])
    db.get_roster.assert_not_called()


def test_multiple_open_seasons_require_selection():
    db = Mock()
    db.get_setting.return_value = ""
    db.list_seasons.return_value = [{"id": "a"}, {"id": "b"}]
    assert current_season_id(db) == ""
    db.get_setting.return_value = "a"
    db.get_season.return_value = {"id": "a"}
    assert current_season_id(db) == "a"


def test_incomplete_experiment_statistics_excluded():
    runner = ExperimentRunner(Mock(), Mock())
    result = runner._aggregate({}, [
        {"arm": "A", "status": "completed", "winner": "purple", "team_totals": {"purple": 10}},
        {"arm": "A", "status": "running", "incomplete": True, "winner": "orange",
         "team_totals": {"orange": 1000}},
    ])["arms"][0]
    assert result["completed"] == 1
    assert result["wins_decided"] == 1
    assert result["score"]["mean"] == 10
    assert result["score"]["n"] == 1


def test_campaign_reputation_initialization():
    state = SimpleNamespace(agents={
        "a": SimpleNamespace(team="purple", trust=50),
        "b": SimpleNamespace(team="orange", trust=50)})
    apply_campaign_reputation(state, {"campaign_reputation": {"purple": 73}})
    assert state.agents["a"].trust == 73
    assert state.agents["b"].trust == 50


@pytest.mark.parametrize("models,verified", [([], False), ([{"id": "chosen"}], True)])
def test_discovery_verification_does_not_claim_real_inference(models, verified):
    from black_arena.server.integrity import _validate_side
    db = Mock()
    db.get_endpoint.return_value = {"id": "ep", "kind": "openai_compat", "name": "probe"}
    adapter = Mock()
    adapter.discover.return_value = models
    checks = []
    with patch("black_arena.adapters.base.get_adapter", return_value=adapter):
        ok, _ = _validate_side(db, "purple", {"agents": [{"id": "a", "endpoint_id": "ep",
                               "model": "chosen"}]}, "live", checks, None, set())
    assert ok
    check = next(c for c in checks if "verified" in c)
    assert check["verified"] is verified
    assert "not independently verified" in check["detail"] if verified else "manual identifier unverified" in check["detail"]


def test_research_match_registry_and_shutdown_gate():
    from black_arena.server.http import AppContext
    ctx = AppContext(Mock(), "", Mock(), "fixture")
    runner = Mock()
    runner.match_id = "match-a"
    runner.start.return_value = {"ok": True}
    assert ctx.start_research_match(runner) == {"ok": True}
    assert ctx.runner("match-a") is runner
    rival = Mock()
    rival.match_id = "match-a"
    assert "error" in ctx.start_research_match(rival)
    rival.start.assert_not_called()
    ctx.shutting_down.set()
    rival.match_id = "match-b"
    assert "error" in ctx.start_research_match(rival)
    assert ctx.runner("match-b") is None
    rival.start.assert_not_called()


def test_duplicate_research_execution_and_exception_cleanup():
    from black_arena.server.http import AppContext
    from black_arena.server.api import ApiError
    ctx = AppContext(Mock(), "", Mock(), "fixture")
    key = ("experiment", "e")
    duplicate = Mock()
    def active():
        with pytest.raises(ApiError) as exc:
            ctx.run_research(key, duplicate)
        assert exc.value.status == 409
        raise RuntimeError("fixture failure")
    with pytest.raises(RuntimeError, match="fixture failure"):
        ctx.run_research(key, active)
    duplicate.assert_not_called()
    assert not ctx.research_active
    assert ctx.run_research(key, lambda: "recovered") == "recovered"
    ctx.shutting_down.set()
    with pytest.raises(ApiError) as exc:
        ctx.run_research(key, duplicate)
    assert exc.value.status == 503
    duplicate.assert_not_called()


def test_sse_header_disconnect_unsubscribes():
    from black_arena.server.http import Handler
    handler = object.__new__(Handler)
    handler.ctx = Mock()
    subscription = handler.ctx.hub.subscribe.return_value
    handler.send_response = Mock(side_effect=BrokenPipeError)
    handler._serve_sse("match_id=m")
    handler.ctx.hub.unsubscribe.assert_called_once_with(subscription)
    assert handler.close_connection is True

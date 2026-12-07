"""External participant registration must be bound to preflight."""
from copy import deepcopy
from unittest.mock import Mock
import pytest
from black_arena.server.integrity import (
    participant_config_hash, competition_fingerprint, validate_competition_config,
)


def registration():
    return {"id": "p", "type": "external_platform", "architecture": "test",
            "platform_version": "1", "capabilities": {"inference_source": "declared"},
            "contact_url": "http://127.0.0.1:12345", "secret": "fixture",
            "status": "online", "last_heartbeat": 1}


@pytest.mark.parametrize("key,value", [
    ("id", "other"), ("type", "other"), ("architecture", "other"),
    ("platform_version", "2"), ("capabilities", {"inference_source": "fixture"}),
    ("contact_url", "http://127.0.0.1:12346"),
])
def test_registration_changes_invalidate_fingerprint(key, value):
    p = registration()
    cfg = {"roster": {"purple": [{"participant_id": "p",
                                  "participant_hash": participant_config_hash(p)}]}}
    changed = deepcopy(cfg)
    p[key] = value
    changed["roster"]["purple"][0]["participant_hash"] = participant_config_hash(p)
    assert competition_fingerprint(changed) != competition_fingerprint(cfg)


def test_volatile_metadata_and_credentials_do_not_change_hash():
    p = registration()
    assert participant_config_hash(p) == participant_config_hash(
        {**p, "secret": "rotated", "status": "offline", "last_heartbeat": 99})


def test_preflight_binds_registered_participant():
    db = Mock()
    db.get_scenario.return_value = {"id": "s", "definition": {"seed": 42}}
    p = registration()
    db.get_participant.side_effect = lambda _: dict(p)
    body = {"scenario_id": "s", "execution_mode": "live",
            "roster": {"purple": {"agents": [{"id": "a", "participant_id": "p"}]},
                       "orange": {"agents": [{"id": "b", "remote": {"lab_id": "lab"}}]}}}
    first = validate_competition_config(db, body)
    assert first["ready"], first["checks"]
    p["contact_url"] = "http://127.0.0.1:12346"
    second = validate_competition_config(db, body)
    assert second["ready"], second["checks"]
    assert first["fingerprint"] != second["fingerprint"]


@pytest.mark.parametrize("status", ["created", "interrupted"])
@pytest.mark.parametrize("changed", ["contact_url", "capabilities", "deleted"])
def test_start_refuses_participant_registration_drift(status, changed):
    from unittest.mock import patch
    from black_arena.server.conductor import MatchRunner
    original = registration()
    current = deepcopy(original)
    if changed == "deleted":
        current = None
    elif changed == "contact_url":
        current[changed] = "http://127.0.0.1:12346"
    else:
        current[changed] = {"inference_source": "fixture"}
    db = Mock()
    agent = {"id": "a", "participant_id": "p"}
    db.get_match.return_value = {
        "id": "m", "status": status, "scenario_id": "s", "seed": 42,
        "roster": {"purple": {"agents": [agent]}},
        "config": {"validated_config": {"scenario_id": "s", "seed": 42,
                   "roster": {"purple": [{**agent,
                       "participant_hash": participant_config_hash(original)}]}}},
    }
    db.get_scenario.return_value = {"definition": {"id": "s"}}
    db.get_participant.return_value = current
    with patch("black_arena.server.conductor.get_scheduler"), \
         patch("black_arena.server.conductor.resolve_effective_scenario",
               return_value={"id": "s", "seed": 42}), \
         patch("black_arena.server.conductor.validate_scenario",
               side_effect=lambda doc: doc), \
         patch("black_arena.server.conductor.WitnessRecorder") as recorder:
        runner = MatchRunner("m", db)
        result = runner.start()
    assert "configuration integrity failure" in result["error"]
    assert "purple" in result["error"]
    assert runner._thread is None
    recorder.assert_not_called()
    db.update_match.assert_not_called()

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

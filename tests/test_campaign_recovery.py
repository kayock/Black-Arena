"""Regression tests for durable campaign checkpoint commits and recovery."""
import sqlite3
from unittest.mock import Mock, patch

import pytest

from black_arena.storage.db import Database
from black_arena.server.campaigns import CampaignRunner


@pytest.fixture
def campaign_db(tmp_path):
    db = Database(str(tmp_path / "campaign.sqlite"))
    db.upsert_campaign({
        "id": "c", "name": "Campaign", "scenario_id": "s", "mode": "fixture",
        "config": {"scenario_id": "s", "rounds": 1,
                   "sides": {"purple": {"agents": [{"id": "p"}]},
                             "orange": {"agents": [{"id": "o"}]}}},
        "state": {"round": 0}, "status": "created", "current_round": 0,
    })
    db.create_match({"id": "m", "kind": "campaign", "parent_match_id": "c",
                     "config": {"round": 1}, "status": "completed",
                     "winner": "purple"})
    try:
        yield db
    finally:
        db._wconn().close()
        db.close()


def test_atomic_checkpoint_and_duplicate_round_rejection(campaign_db):
    db = campaign_db
    db.commit_campaign_round("c", 0, {"round": 1}, "done", "m", {"winner": "purple"})
    assert db.get_campaign("c")["current_round"] == 1
    assert db.get_campaign("c")["state"]["round"] == 1
    assert db.list_campaign_rounds("c")[0]["match_id"] == "m"
    with pytest.raises(ValueError, match="checkpoint changed"):
        db.commit_campaign_round("c", 0, {"round": 1}, "done", "m", {})
    assert len(db.list_campaign_rounds("c")) == 1


def test_checkpoint_transaction_rolls_back_after_history_insert(campaign_db):
    db = campaign_db
    db.execute("CREATE TRIGGER reject_checkpoint BEFORE UPDATE ON campaigns "
               "BEGIN SELECT RAISE(ABORT, 'fixture rollback'); END")
    with pytest.raises(sqlite3.IntegrityError, match="fixture rollback"):
        db.commit_campaign_round("c", 0, {"round": 1}, "done", "m", {})
    assert db.get_campaign("c")["current_round"] == 0
    assert db.list_campaign_rounds("c") == []
    db.execute("DROP TRIGGER reject_checkpoint")
    db.commit_campaign_round("c", 0, {"round": 1}, "done", "m", {})
    assert len(db.list_campaign_rounds("c")) == 1


def test_unfinished_match_cannot_advance_checkpoint(campaign_db):
    db = campaign_db
    db.update_match("m", {"status": "interrupted"})
    with pytest.raises(ValueError, match="not completed"):
        db.commit_campaign_round("c", 0, {"round": 1}, "done", "m", {})
    assert db.get_campaign("c")["current_round"] == 0
    assert not db.list_campaign_rounds("c")


def test_existing_completed_round_recovers_without_new_match(campaign_db):
    db = campaign_db
    db.save_score("m", {"teams": {"purple": {"raw": {}, "weighted": {"points": 10}},
                                "orange": {"raw": {}, "weighted": {"points": 2}}}})
    with patch.object(db, "get_scenario", return_value={"id": "s"}), \
         patch("black_arena.server.api.create_validated_competition") as create:
        result = CampaignRunner(db, Mock()).run_next_round("c")
        create.assert_not_called()
    assert result["match_id"] == "m", result
    assert result["checkpoint"]["round"] == 1
    assert result["totals"] == {"purple": 10, "orange": 2}
    assert len(db.list_matches()) == 1
    assert len(db.list_campaign_rounds("c")) == 1

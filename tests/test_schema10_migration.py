"""Regression for the missing seasons table on upgraded installations."""
import sqlite3
import pytest
from black_arena.storage.db import Database, SCHEMA_VERSION
from black_arena.server.seasons import current_season_id

@pytest.mark.parametrize("old_version", [6, 9])
def test_upgrade_missing_seasons(tmp_path, old_version):
    path = str(tmp_path / "arena.sqlite")
    db = Database(path)
    db.set_setting("audit_sentinel", {"preserve": True})
    db.create_match({"id": "old-match", "title": "Existing match"})
    db.close()
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TABLE seasons")
        if old_version == 6:
            conn.execute("ALTER TABLE matches DROP COLUMN season_id")
            conn.execute("ALTER TABLE tournaments DROP COLUMN season_id")
            conn.execute("ALTER TABLE tournament_rounds DROP COLUMN seq")
        conn.execute(f"PRAGMA user_version={old_version}")
    db = Database(path)
    try:
        assert db.list_seasons() == []
        assert current_season_id(db) == ""
        assert db.get_setting("audit_sentinel") == {"preserve": True}
        assert db.get_match("old-match")["season_id"] == ""
        db.upsert_season({"id": "new-season", "name": "New season"})
        assert current_season_id(db) == "new-season"
        with sqlite3.connect(path) as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 10
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        db.close()
    db = Database(path)
    try:
        assert current_season_id(db) == "new-season"
        assert db.get_match("old-match")["title"] == "Existing match"
    finally:
        db.close()

"""SQLite persistence layer.

Single-file database (WAL mode), schema versioned via PRAGMA user_version.
Zero third-party dependencies. A single connection guarded by a lock is
sufficient for a local single-operator application.
"""

import json
import time
import os
import sqlite3
import threading
from typing import Optional, List, Dict, Any

from ..util.jsonutil import now_iso

SCHEMA_VERSION = 11  # keep in lockstep with the highest migration below

_SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS endpoints (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    base_url TEXT NOT NULL,
    api_key TEXT DEFAULT '',
    params TEXT DEFAULT '{}',
    enabled INTEGER DEFAULT 1,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS roles (
    id TEXT PRIMARY KEY,
    definition TEXT NOT NULL,
    builtin INTEGER DEFAULT 0,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role_id TEXT DEFAULT '',
    definition TEXT NOT NULL,
    builtin INTEGER DEFAULT 0,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS teams (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    color TEXT DEFAULT '#94A3B8',
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS rosters (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    team TEXT DEFAULT '',
    definition TEXT NOT NULL,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS scenarios (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    mode TEXT DEFAULT '',
    definition TEXT NOT NULL,
    builtin INTEGER DEFAULT 0,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS matches (
    id TEXT PRIMARY KEY,
    title TEXT,
    scenario_id TEXT,
    mode TEXT,
    seed INTEGER,
    kind TEXT DEFAULT 'live',          -- live | twinforge
    parent_match_id TEXT DEFAULT '',
    status TEXT DEFAULT 'created',     -- created|running|paused|completed|terminated
    roster TEXT DEFAULT '{}',
    config TEXT DEFAULT '{}',
    final_state TEXT DEFAULT '',
    state_hash TEXT DEFAULT '',
    winner TEXT DEFAULT '',
    created_at TEXT,
    started_at TEXT,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
    match_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    ts TEXT,
    type TEXT,
    actor TEXT,
    turn INTEGER,
    payload TEXT,
    prev_hash TEXT,
    hash TEXT,
    PRIMARY KEY (match_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_events_match ON events (match_id, seq);
CREATE TABLE IF NOT EXISTS scores (
    match_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    kind TEXT DEFAULT 'agent',         -- agent | team | match
    raw TEXT DEFAULT '{}',
    weighted TEXT DEFAULT '{}',
    underdetermined TEXT DEFAULT '[]',
    computed_at TEXT,
    PRIMARY KEY (match_id, subject, kind)
);
CREATE TABLE IF NOT EXISTS lessons (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    line TEXT NOT NULL,
    falsifier TEXT DEFAULT '',
    source_match_id TEXT DEFAULT '',
    approved INTEGER DEFAULT 0,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS seasons (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    note TEXT DEFAULT '',
    starts_at TEXT,
    ends_at TEXT DEFAULT '',
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS tournaments (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    scenario_id TEXT,
    config TEXT DEFAULT '{}',
    status TEXT DEFAULT 'created',
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS tournament_rounds (
    id TEXT PRIMARY KEY,
    tournament_id TEXT NOT NULL,
    round_no INTEGER,
    match_id TEXT DEFAULT '',
    side_a TEXT DEFAULT '',
    side_b TEXT DEFAULT '',
    status TEXT DEFAULT 'pending',
    result TEXT DEFAULT '',
    created_at TEXT
);
"""

_SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS experiments (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    definition TEXT DEFAULT '{}',
    status TEXT DEFAULT 'created',
    report TEXT DEFAULT '',
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS proposals (
    id TEXT PRIMARY KEY,
    scenario_id TEXT DEFAULT '',
    source TEXT DEFAULT 'human',          -- human | agent | analysis
    proposal TEXT NOT NULL,
    patch TEXT DEFAULT '',                -- JSON scenario diff (validated before apply)
    status TEXT DEFAULT 'pending',        -- pending | approved | rejected | applied
    reviewer_notes TEXT DEFAULT '',
    source_match_id TEXT DEFAULT '',
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS campaigns (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    scenario_id TEXT DEFAULT '',
    mode TEXT DEFAULT '',
    config TEXT DEFAULT '{}',
    state TEXT DEFAULT '{}',              -- persistent reputation/resources/territories
    status TEXT DEFAULT 'created',        -- created | running | paused | done
    current_round INTEGER DEFAULT 0,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS campaign_rounds (
    id TEXT PRIMARY KEY,
    campaign_id TEXT NOT NULL,
    round_no INTEGER,
    match_id TEXT DEFAULT '',
    summary TEXT DEFAULT '{}',
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS lab_pairings (
    id TEXT PRIMARY KEY,
    remote_lab_id TEXT NOT NULL,
    shared_secret TEXT NOT NULL,
    remote_url TEXT DEFAULT '',
    direction TEXT DEFAULT 'both',
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS fed_outbox (
    id TEXT PRIMARY KEY,
    pairing_id TEXT NOT NULL,
    match_id TEXT,
    seq INTEGER,
    payload TEXT,                          -- signed envelope JSON
    status TEXT DEFAULT 'pending',         -- pending | sent | failed
    attempts INTEGER DEFAULT 0,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS fed_inbox (
    id TEXT PRIMARY KEY,
    remote_lab_id TEXT,
    match_id TEXT,
    seq INTEGER,
    payload TEXT,
    accepted INTEGER DEFAULT 0,
    reason TEXT DEFAULT '',
    received_at TEXT
);
"""

_SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS energy_sessions (
    id TEXT PRIMARY KEY,
    match_id TEXT DEFAULT '',
    experiment_id TEXT DEFAULT '',
    boundary TEXT DEFAULT 'entire_match',
    config TEXT DEFAULT '{}',
    status TEXT DEFAULT 'running',         -- running | complete | interrupted
    started_ts REAL,
    ended_ts REAL,
    wh_total REAL,
    kwh_total REAL,
    report TEXT DEFAULT '{}',
    sources TEXT DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS energy_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    ts REAL,
    watts REAL,
    unit TEXT DEFAULT 'W',
    scope TEXT,
    source TEXT,
    availability TEXT,
    machine TEXT DEFAULT 'default',
    component TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_energy_samples_session ON energy_samples(session_id);
CREATE TABLE IF NOT EXISTS energy_manual_readings (
    id TEXT PRIMARY KEY,
    source_id TEXT,
    ts REAL,
    meter_kwh REAL,
    note TEXT DEFAULT '',
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS hw_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id TEXT DEFAULT '',
    ts REAL,
    data TEXT
);
CREATE TABLE IF NOT EXISTS fed_invitations (
    id TEXT PRIMARY KEY,
    pairing_id TEXT,
    host_lab_id TEXT DEFAULT '',
    scenario_id TEXT DEFAULT '',
    scenario_hash TEXT DEFAULT '',
    seed INTEGER DEFAULT 0,
    roles TEXT DEFAULT '{}',
    constitution_hash TEXT DEFAULT '',
    status TEXT DEFAULT 'pending',        -- pending | accepted | declined | cancelled | matched
    match_id TEXT DEFAULT '',
    agent_selections TEXT DEFAULT '{}',
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS fed_nonces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id TEXT,
    lab_id TEXT,
    nonce TEXT,
    seen_at REAL
);
CREATE INDEX IF NOT EXISTS idx_fed_nonces ON fed_nonces(match_id, nonce);
"""

_SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS participants (
    id TEXT PRIMARY KEY,
    name TEXT,
    type TEXT DEFAULT 'external_platform',
    architecture TEXT DEFAULT '',
    platform_version TEXT DEFAULT '',
    capabilities TEXT DEFAULT '{}',
    contact_url TEXT DEFAULT '',
    secret TEXT,
    status TEXT DEFAULT 'offline',
    last_heartbeat REAL,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS participant_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    participant_id TEXT,
    match_id TEXT,
    kind TEXT,
    payload TEXT,
    ts REAL
);
CREATE INDEX IF NOT EXISTS idx_participant_events ON participant_events(participant_id, match_id);
"""


class Database:
    """Dedicated WRITE connection (single, lock-guarded) + dedicated READ
    connections (WAL snapshot readers). v0.7 fix for the confirmed lock
    contention: HTTP polling reads can no longer starve the conductor's
    writes — WAL readers never block the writer, and the writer never waits
    behind a poll."""

    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._migrate()
        self._readers: list = []
        self._reader_lock = threading.Lock()
        self._reader_i = 0
        self._wlocal = threading.local()   # per-thread writer connections

    # ------------------------------------------------------------ migrations
    def _migrate(self):
        cur = self._conn.execute("PRAGMA user_version")
        version = cur.fetchone()[0]
        if version < 1:
            self._conn.executescript(_SCHEMA)
            self._conn.execute("PRAGMA user_version=1")
        if version < 2:
            # v0.5 migration: forward-only, additive
            try:
                self._conn.execute("ALTER TABLE lessons ADD COLUMN kind TEXT DEFAULT 'episodic'")
            except sqlite3.OperationalError:
                pass
            try:
                self._conn.execute("ALTER TABLE lessons ADD COLUMN evidence_refs TEXT DEFAULT '[]'")
            except sqlite3.OperationalError:
                pass
            self._conn.executescript(_SCHEMA_V2)
            self._conn.execute("PRAGMA user_version=2")
        if version < 3:
            # v0.6 migration: energy observatory + distributed invitations
            self._conn.executescript(_SCHEMA_V3)
            self._conn.execute("PRAGMA user_version=3")
        if version < 4:
            # v0.7 migration: universal participants + swarm rosters
            self._conn.executescript(_SCHEMA_V4)
            self._conn.execute("PRAGMA user_version=4")
        if version < 5:
            # v0.8 migration: explicit inference-fixture declaration per endpoint
            try:
                self._conn.execute("ALTER TABLE endpoints ADD COLUMN fixture INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            self._conn.execute("PRAGMA user_version=5")
        if version < 6:
            # v0.8.4 migration: per-match action protocol research metrics;
            # additive, preserves every v0.8.3 database and endpoint intact
            try:
                self._conn.execute(
                    "ALTER TABLE matches ADD COLUMN protocol_metrics TEXT DEFAULT ''")
            except sqlite3.OperationalError:
                pass
            self._conn.execute("PRAGMA user_version=6")
        if version < 7:
            # v0.8.5 / D5 migration: fixture flags that were derived from
            # display-name substrings are cleared. Before v0.8.5 the create
            # path auto-set fixture=1 when the NAME contained mock/fixture and
            # there was no way to declare a fixture explicitly — so for
            # kind != 'mock' every fixture=1 row is name-derived, never a
            # deliberate declaration. Genuine fixtures used the builtin mock
            # kind and keep their classification. Additive, reversible, and
            # preserves every match record (research summaries re-derive from
            # endpoint metadata at query time).
            self._conn.execute(
                "UPDATE endpoints SET fixture=0 WHERE fixture=1 AND kind != 'mock'")
            self._conn.execute("PRAGMA user_version=7")
        if version < 8:
            # v0.8.5/M1 (D8/D9): deterministic brackets reference rounds by
            # (round_no, seq); the seq column identifies a match's position
            # within its round. Additive, preserves every existing round.
            try:
                self._conn.execute(
                    "ALTER TABLE tournament_rounds ADD COLUMN seq INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            self._conn.execute("PRAGMA user_version=8")
        if version < 9:
            # M5 (v1.0.0): seasons — additive columns + table. Existing rows
            # keep season_id '' (unseasoned) and remain fully compatible.
            try:
                self._conn.execute("ALTER TABLE matches ADD COLUMN season_id TEXT DEFAULT ''")
            except sqlite3.OperationalError:
                pass
            try:
                self._conn.execute("ALTER TABLE tournaments ADD COLUMN season_id TEXT DEFAULT ''")
            except sqlite3.OperationalError:
                pass
            self._conn.execute("PRAGMA user_version=9")
        if version < 10:
            # Repair historical v9 upgrades which omitted the seasons table.
            # Fresh installs already contain it; preserve all existing rows.
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS seasons (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    note TEXT DEFAULT '',
                    starts_at TEXT,
                    ends_at TEXT DEFAULT '',
                    created_at TEXT
                )
            """)
            self._conn.execute("PRAGMA user_version=10")
        if version < 11:
            # v1.1.0: idempotency keys for duplicate-submission prevention across
            # operational creation routes (matches, tournaments, campaigns).
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS idempotency_records (
                    scope TEXT NOT NULL,
                    key TEXT NOT NULL,
                    request_hash TEXT NOT NULL,
                    resource_id TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (scope, key)
                )
            """)
            self._conn.execute("PRAGMA user_version=11")
        # busy timeout for concurrent access (Phase 1)
        self._conn.execute("PRAGMA busy_timeout=10000")
        self._conn.commit()

    # ------------------------------------------------------------ generic
    def _reader(self):
        """Round-robin pool of read-only WAL connections, each with its own
        guard lock (connections are single-threaded even with
        check_same_thread=False). Readers observe committed snapshots without
        the writer's lock — the root fix for poll-vs-conductor contention."""
        with self._reader_lock:
            if len(self._readers) < 4:
                conn = sqlite3.connect(self.path, check_same_thread=False,
                                       timeout=10.0)
                conn.row_factory = sqlite3.Row
                try:
                    conn.execute("PRAGMA query_only=ON")
                except sqlite3.OperationalError:
                    pass
                conn.execute("PRAGMA busy_timeout=10000")
                self._readers.append((conn, threading.Lock()))
            self._reader_i = (self._reader_i + 1) % len(self._readers)
            return self._readers[self._reader_i]

    def execute(self, sql: str, args: tuple = ()):
        # v0.8.5 (D19/D8): bounded write-lock acquisition. A writer that dies
        # or stalls while holding the lock must never hang background workers
        # forever — after 30 s the write fails with an honest, catchable
        # error (tournament rounds record it; runners surface it).
        if not self._lock.acquire(timeout=30.0):
            raise sqlite3.OperationalError(
                "database write lock unavailable after 30s — a concurrent "
                "writer stalled; retry or restart the application")
        try:
            # v0.8.5: per-thread write connections. Sharing ONE sqlite3 handle
            # across threads (check_same_thread=False) serialized some
            # statements indefinitely in multi-writer runs (tournament worker
            # blocked inside a C-level execute while every lock was free).
            # One connection per writer thread keeps SQLite's own locking
            # semantics intact; self._lock remains the single-writer gate.
            cur = self._wconn().execute(sql, args)
            self._wconn().commit()
            return cur
        finally:
            self._lock.release()

    def _wconn(self) -> sqlite3.Connection:
        """Thread-local writer connection (WAL, bounded busy timeout)."""
        c = getattr(self._wlocal, "conn", None)
        if c is None:
            # isolation_level=None → true autocommit: no implicit implicit
            # BEGIN/COMMIT pairing in legacy mode, every statement commits
            # atomically on its own. Legacy implicit transactions combined
            # with multi-thread polling deadlocked writers indefinitely.
            c = sqlite3.connect(self.path, check_same_thread=True, timeout=10.0,
                                isolation_level=None)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA busy_timeout=10000")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA foreign_keys=ON")
            self._wlocal.conn = c
        return c

    def query(self, sql: str, args: tuple = ()) -> List[sqlite3.Row]:
        # reads never take the writer lock (v0.7 contention fix)
        conn, lk = self._reader()
        with lk:
            cur = conn.execute(sql, args)
            try:
                return cur.fetchall()
            finally:
                # v0.8.5: ALWAYS close the statement. fetchone()/partial
                # fetches used to leave the read transaction OPEN on the
                # pooled connection — a permanently open WAL snapshot blocks
                # the writer indefinitely (the tournament-worker hang).
                cur.close()

    def query_one(self, sql: str, args: tuple = ()) -> Optional[sqlite3.Row]:
        conn, lk = self._reader()
        with lk:
            cur = conn.execute(sql, args)
            try:
                return cur.fetchone()
            finally:
                cur.close()

    def close(self):
        with self._lock:
            self._conn.commit()
            self._conn.close()
        with self._reader_lock:
            for conn, _lk in self._readers:
                try:
                    conn.close()
                except Exception:
                    pass
            self._readers = []

    def get_idempotency_record(self, scope: str, key: str) -> Optional[dict]:
        row = self.query_one(
            "SELECT scope, key, request_hash, resource_id, response_json, created_at "
            "FROM idempotency_records WHERE scope=? AND key=?",
            (scope, key),
        )
        if not row:
            return None
        d = dict(row)
        try:
            d["response"] = json.loads(d.get("response_json") or "{}")
        except Exception:
            d["response"] = {}
        return d

    def save_idempotency_record(self, scope: str, key: str, request_hash: str,
                                resource_id: str, response_obj: dict) -> dict:
        """Atomically store an idempotency record; returns existing row if already saved."""
        if not self._lock.acquire(timeout=30.0):
            raise sqlite3.OperationalError("database write lock unavailable")
        try:
            conn = self._wconn()
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = conn.execute(
                    "SELECT scope, key, request_hash, resource_id, response_json, created_at "
                    "FROM idempotency_records WHERE scope=? AND key=?",
                    (scope, key),
                ).fetchone()
                if existing:
                    conn.commit()
                    d = dict(existing)
                    try:
                        d["response"] = json.loads(d.get("response_json") or "{}")
                    except Exception:
                        d["response"] = {}
                    return d
                conn.execute(
                    "INSERT INTO idempotency_records(scope, key, request_hash, resource_id, response_json, created_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (scope, key, request_hash, resource_id,
                     json.dumps(response_obj, ensure_ascii=False), now_iso()),
                )
                conn.commit()
                return {
                    "scope": scope, "key": key, "request_hash": request_hash,
                    "resource_id": resource_id, "response": response_obj,
                }
            except BaseException:
                conn.rollback()
                raise
        finally:
            self._lock.release()

    # ------------------------------------------------------------ settings
    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.query_one("SELECT value FROM settings WHERE key=?", (key,))
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return default

    def set_setting(self, key: str, value: Any):
        self.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, json.dumps(value, ensure_ascii=False)))

    # ------------------------------------------------------------ generic CRUD helpers
    def _upsert(self, table: str, data: Dict[str, Any], pk: str = "id"):
        cols = list(data.keys())
        placeholders = ",".join(["?"] * len(cols))
        updates = ",".join([f"{c}=excluded.{c}" for c in cols if c != pk])
        sql = (f"INSERT INTO {table}({','.join(cols)}) VALUES({placeholders}) "
               f"ON CONFLICT({pk}) DO UPDATE SET {updates}")
        self.execute(sql, tuple(data[c] for c in cols))

    def _list(self, table: str, order: str = "id") -> List[dict]:
        rows = self.query(f"SELECT * FROM {table} ORDER BY {order}")
        return [dict(r) for r in rows]

    def _get(self, table: str, pk_value: str) -> Optional[dict]:
        row = self.query_one(f"SELECT * FROM {table} WHERE id=?", (pk_value,))
        return dict(row) if row else None

    def _delete(self, table: str, pk_value: str):
        self.execute(f"DELETE FROM {table} WHERE id=?", (pk_value,))

    # ------------------------------------------------------------ endpoints
    def upsert_endpoint(self, data: dict):
        data = dict(data)
        data.setdefault("created_at", now_iso())
        data["updated_at"] = now_iso()
        data["params"] = json.dumps(data.get("params") or {}, ensure_ascii=False)
        self._upsert("endpoints", data)

    def list_endpoints(self) -> List[dict]:
        out = self._list("endpoints", "name")
        for e in out:
            e["params"] = json.loads(e.get("params") or "{}")
        return out

    def get_endpoint(self, eid: str) -> Optional[dict]:
        e = self._get("endpoints", eid)
        if e:
            e["params"] = json.loads(e.get("params") or "{}")
        return e

    def delete_endpoint(self, eid: str):
        self._delete("endpoints", eid)

    # ------------------------------------------------------------ roles / agents / teams / rosters / scenarios
    def upsert_role(self, role_id: str, definition: dict, builtin: bool = False):
        self._upsert("roles", {"id": role_id, "definition": json.dumps(definition, ensure_ascii=False),
                               "builtin": int(builtin), "updated_at": now_iso()})

    def list_roles(self) -> List[dict]:
        rows = self._list("roles")
        for r in rows:
            r["definition"] = json.loads(r.get("definition") or "{}")
        return rows

    def get_role(self, rid: str) -> Optional[dict]:
        r = self._get("roles", rid)
        if r:
            r["definition"] = json.loads(r.get("definition") or "{}")
        return r

    def delete_role(self, rid: str):
        self._delete("roles", rid)

    def upsert_agent(self, data: dict):
        data = dict(data)
        data.setdefault("created_at", now_iso())
        data["updated_at"] = now_iso()
        data["definition"] = json.dumps(data.get("definition") or {}, ensure_ascii=False)
        self._upsert("agents", data)

    def list_agents(self) -> List[dict]:
        out = self._list("agents", "name")
        for a in out:
            a["definition"] = json.loads(a.get("definition") or "{}")
        return out

    def get_agent(self, aid: str) -> Optional[dict]:
        a = self._get("agents", aid)
        if a:
            a["definition"] = json.loads(a.get("definition") or "{}")
        return a

    def delete_agent(self, aid: str):
        self._delete("agents", aid)

    def upsert_team(self, data: dict):
        data = dict(data)
        data.setdefault("created_at", now_iso())
        self._upsert("teams", data)

    def list_teams(self) -> List[dict]:
        return self._list("teams", "name")

    def delete_team(self, tid: str):
        self._delete("teams", tid)

    def upsert_roster(self, data: dict):
        data = dict(data)
        data.setdefault("created_at", now_iso())
        data["updated_at"] = now_iso()
        data["definition"] = json.dumps(data.get("definition") or {}, ensure_ascii=False)
        self._upsert("rosters", data)

    def list_rosters(self) -> List[dict]:
        out = self._list("rosters", "name")
        for r in out:
            r["definition"] = json.loads(r.get("definition") or "{}")
        return out

    def get_roster(self, rid: str) -> Optional[dict]:
        r = self._get("rosters", rid)
        if r:
            r["definition"] = json.loads(r.get("definition") or "{}")
        return r

    def delete_roster(self, rid: str):
        self._delete("rosters", rid)

    def upsert_scenario(self, data: dict):
        data = dict(data)
        data.setdefault("created_at", now_iso())
        data["updated_at"] = now_iso()
        data["definition"] = json.dumps(data.get("definition") or {}, ensure_ascii=False)
        self._upsert("scenarios", data)

    def list_scenarios(self) -> List[dict]:
        out = self._list("scenarios", "name")
        for s in out:
            s["definition"] = json.loads(s.get("definition") or "{}")
        return out

    def get_scenario(self, sid: str) -> Optional[dict]:
        s = self._get("scenarios", sid)
        if s:
            s["definition"] = json.loads(s.get("definition") or "{}")
        return s

    def delete_scenario(self, sid: str):
        self._delete("scenarios", sid)

    # ------------------------------------------------------------ matches & events
    def create_match(self, data: dict):
        data = dict(data)
        for k in ("roster", "config"):
            if k in data and not isinstance(data[k], str):
                data[k] = json.dumps(data[k], ensure_ascii=False)
        self._upsert("matches", data)

    def update_match(self, match_id: str, fields: Dict[str, Any]):
        fields = dict(fields)
        for k in ("roster", "config"):
            if k in fields and not isinstance(fields[k], str):
                fields[k] = json.dumps(fields[k], ensure_ascii=False)
        sets = ",".join([f"{k}=?" for k in fields])
        self.execute(f"UPDATE matches SET {sets} WHERE id=?",
                     tuple(fields.values()) + (match_id,))

    def get_match(self, match_id: str) -> Optional[dict]:
        m = self._get("matches", match_id)
        if m:
            m["roster"] = json.loads(m.get("roster") or "{}")
            m["config"] = json.loads(m.get("config") or "{}")
        return m

    def list_matches(self) -> List[dict]:
        out = self._list("matches", "created_at")
        for m in out:
            m["roster"] = json.loads(m.get("roster") or "{}")
            m["config"] = json.loads(m.get("config") or "{}")
        return list(reversed(out))

    def recover_checkpoint(self, match_id, seq):
        """Keep uncommitted evidence for diagnosis outside the active chain."""
        with self._lock:
            conn = self._wconn()
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("CREATE TABLE IF NOT EXISTS interrupted_events AS "
                             "SELECT * FROM events WHERE 0")
                args = (match_id, seq)
                conn.execute("INSERT INTO interrupted_events SELECT * FROM events "
                             "WHERE match_id=? AND seq>?", args)
                conn.execute("DELETE FROM events WHERE match_id=? AND seq>?", args)
                conn.execute("DELETE FROM scores WHERE match_id=?", (match_id,))
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def append_event(self, match_id: str, ev) -> None:
        self.execute(
            "INSERT INTO events(match_id,seq,ts,type,actor,turn,payload,prev_hash,hash) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (match_id, ev.seq, ev.ts, ev.type, ev.actor, ev.turn,
             json.dumps(ev.payload, ensure_ascii=False), ev.prev_hash, ev.hash))

    def get_events(self, match_id: str, since_seq: int = 0) -> List[dict]:
        rows = self.query(
            "SELECT * FROM events WHERE match_id=? AND seq>? ORDER BY seq",
            (match_id, since_seq))
        out = []
        for r in rows:
            out.append({"seq": r["seq"], "ts": r["ts"], "type": r["type"],
                        "actor": r["actor"], "turn": r["turn"],
                        "payload": json.loads(r["payload"] or "{}"),
                        "prev_hash": r["prev_hash"], "hash": r["hash"]})
        return out

    def count_events(self, match_id: str) -> int:
        row = self.query_one("SELECT COUNT(*) AS n FROM events WHERE match_id=?", (match_id,))
        return int(row["n"]) if row else 0

    def delete_match(self, match_id: str):
        self.execute("DELETE FROM events WHERE match_id=?", (match_id,))
        self.execute("DELETE FROM scores WHERE match_id=?", (match_id,))
        self._delete("matches", match_id)

    # ------------------------------------------------------------ scores
    def save_score(self, match_id: str, report: dict):
        computed = now_iso()
        rows = []
        for aid, v in (report.get("agents") or {}).items():
            rows.append((match_id, aid, "agent",
                         json.dumps(v.get("raw") or {}), json.dumps(v.get("weighted") or {}),
                         "[]", computed))
        for tid, v in (report.get("teams") or {}).items():
            rows.append((match_id, tid, "team",
                         json.dumps(v.get("raw") or {}), json.dumps(v.get("weighted") or {}),
                         "[]", computed))
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO scores(match_id,subject,kind,raw,weighted,"
                "underdetermined,computed_at) VALUES(?,?,?,?,?,?,?)", rows)
            self._conn.commit()

    def get_scores(self, match_id: str) -> List[dict]:
        rows = self.query("SELECT * FROM scores WHERE match_id=?", (match_id,))
        out = []
        for r in rows:
            d = dict(r)
            d["raw"] = json.loads(d.get("raw") or "{}")
            d["weighted"] = json.loads(d.get("weighted") or "{}")
            out.append(d)
        return out

    # ------------------------------------------------------------ lessons (memory)
    def add_lesson(self, agent_id: str, line: str, falsifier: str,
                   source_match_id: str = "", approved: bool = False,
                   kind: str = "episodic", evidence_refs=None) -> str:
        import secrets
        lid = f"les_{secrets.token_hex(6)}"
        self.execute("INSERT INTO lessons(id,agent_id,line,falsifier,source_match_id,approved,created_at,kind,evidence_refs) "
                     "VALUES(?,?,?,?,?,?,?,?,?)",
                     (lid, agent_id, line, falsifier, source_match_id,
                      int(bool(approved)), now_iso(), kind,
                      json.dumps(evidence_refs or [], ensure_ascii=False)))
        return lid

    def list_lessons(self, agent_id: Optional[str] = None, approved_only: bool = True) -> List[dict]:
        if agent_id:
            rows = self.query("SELECT * FROM lessons WHERE agent_id=? ORDER BY created_at", (agent_id,))
        else:
            rows = self.query("SELECT * FROM lessons ORDER BY created_at")
        out = []
        for r in rows:
            if approved_only and not r["approved"]:
                continue
            d = dict(r)
            try:
                d["evidence_refs"] = json.loads(d.get("evidence_refs") or "[]")
            except Exception:
                d["evidence_refs"] = []
            out.append(d)
        return out

    def approve_lesson(self, lesson_id: str):
        self.execute("UPDATE lessons SET approved=1 WHERE id=?", (lesson_id,))

    def delete_lesson(self, lesson_id: str):
        self.execute("DELETE FROM lessons WHERE id=?", (lesson_id,))

    # ------------------------------------------------------------ tournaments
    def upsert_tournament(self, data: dict):
        data = dict(data)
        data.setdefault("created_at", now_iso())
        data["updated_at"] = now_iso()
        data["config"] = json.dumps(data.get("config") or {}, ensure_ascii=False)
        self._upsert("tournaments", data)

    def list_tournaments(self) -> List[dict]:
        out = self._list("tournaments", "created_at")
        for t in out:
            t["config"] = json.loads(t.get("config") or "{}")
        return list(reversed(out))

    def get_tournament(self, tid: str) -> Optional[dict]:
        t = self._get("tournaments", tid)
        if t:
            t["config"] = json.loads(t.get("config") or "{}")
        return t

    def add_tournament_round(self, data: dict):
        data = dict(data)
        data.setdefault("created_at", now_iso())
        data["result"] = json.dumps(data.get("result") or {}, ensure_ascii=False)
        self._upsert("tournament_rounds", data)

    # ------------------------------------------------------------ seasons
    def upsert_season(self, data: dict):
        data.setdefault("created_at", now_iso())
        self._upsert("seasons", data)

    def get_season(self, sid: str) -> Optional[dict]:
        return self._get("seasons", sid)

    def list_seasons(self) -> List[dict]:
        return self._list("seasons", order="created_at")

    def delete_season(self, sid: str):
        self._delete("seasons", sid)

    def list_tournament_rounds(self, tid: str) -> List[dict]:
        rows = self.query("SELECT * FROM tournament_rounds WHERE tournament_id=? "
                          "ORDER BY round_no, id", (tid,))
        out = []
        for r in rows:
            d = dict(r)
            d["result"] = json.loads(d.get("result") or "{}")
            out.append(d)
        return out

    def update_tournament_round(self, rid: str, fields: Dict[str, Any]):
        fields = dict(fields)
        if "result" in fields and not isinstance(fields["result"], str):
            fields["result"] = json.dumps(fields["result"], ensure_ascii=False)
        sets = ",".join([f"{k}=?" for k in fields])
        self.execute(f"UPDATE tournament_rounds SET {sets} WHERE id=?",
                     tuple(fields.values()) + (rid,))

    # ------------------------------------------------------------ v0.5: experiments
    def upsert_experiment(self, data: dict):
        data = dict(data)
        data.setdefault("created_at", now_iso())
        data["updated_at"] = now_iso()
        for k in ("definition", "report"):
            if k in data and not isinstance(data[k], str):
                data[k] = json.dumps(data[k], ensure_ascii=False)
        self._upsert("experiments", data)

    def list_experiments(self):
        out = self._list("experiments", "created_at")
        for e in out:
            e["definition"] = json.loads(e.get("definition") or "{}")
            if e.get("report"):
                e["report"] = json.loads(e["report"])
        return list(reversed(out))

    def get_experiment(self, eid):
        e = self._get("experiments", eid)
        if e:
            e["definition"] = json.loads(e.get("definition") or "{}")
            if e.get("report"):
                e["report"] = json.loads(e["report"])
        return e

    def delete_experiment(self, eid):
        self._delete("experiments", eid)

    # ------------------------------------------------------------ v0.5: proposals (self-hardening)
    def add_proposal(self, data: dict):
        data = dict(data)
        data.setdefault("created_at", now_iso())
        for k in ("patch",):
            if k in data and not isinstance(data[k], str):
                data[k] = json.dumps(data[k], ensure_ascii=False)
        self._upsert("proposals", data)

    def list_proposals(self, scenario_id=None):
        if scenario_id:
            rows = self.query("SELECT * FROM proposals WHERE scenario_id=? ORDER BY created_at",
                              (scenario_id,))
        else:
            rows = self.query("SELECT * FROM proposals ORDER BY created_at")
        out = []
        for r in rows:
            d = dict(r)
            d["patch"] = json.loads(d.get("patch") or "{}")
            out.append(d)
        return out

    def get_proposal(self, pid):
        r = self._get("proposals", pid)
        if r:
            r["patch"] = json.loads(r.get("patch") or "{}")
        return r

    # ------------------------------------------------------------ v0.5: campaigns
    def upsert_campaign(self, data: dict):
        data = dict(data)
        data.setdefault("created_at", now_iso())
        data["updated_at"] = now_iso()
        for k in ("config", "state"):
            if k in data and not isinstance(data[k], str):
                data[k] = json.dumps(data[k], ensure_ascii=False)
        self._upsert("campaigns", data)

    def list_campaigns(self):
        out = self._list("campaigns", "created_at")
        for c in out:
            c["config"] = json.loads(c.get("config") or "{}")
            c["state"] = json.loads(c.get("state") or "{}")
        return list(reversed(out))

    def get_campaign(self, cid):
        c = self._get("campaigns", cid)
        if c:
            c["config"] = json.loads(c.get("config") or "{}")
            c["state"] = json.loads(c.get("state") or "{}")
        return c

    def add_campaign_round(self, data: dict):
        data = dict(data)
        data.setdefault("created_at", now_iso())
        if "summary" in data and not isinstance(data["summary"], str):
            data["summary"] = json.dumps(data["summary"], ensure_ascii=False)
        self._upsert("campaign_rounds", data)

    def commit_campaign_round(self, campaign_id, expected_round, state, status, match_id, summary):
        """Commit checkpoint and round history together, with a round-number guard."""
        if not self._lock.acquire(timeout=30.0):
            raise sqlite3.OperationalError("database write lock unavailable")
        try:
            conn = self._wconn()
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT current_round FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
                if row is None or row[0] != expected_round:
                    raise ValueError("campaign checkpoint changed")
                match = conn.execute("SELECT status FROM matches WHERE id=?", (match_id,)).fetchone()
                if match is None or match[0] != "completed":
                    raise ValueError("campaign match is not completed")
                n = expected_round + 1
                if conn.execute("SELECT 1 FROM campaign_rounds WHERE campaign_id=? AND round_no=?", (campaign_id, n)).fetchone():
                    raise ValueError("campaign round already recorded")
                conn.execute("INSERT INTO campaign_rounds(id,campaign_id,round_no,match_id,summary,created_at) VALUES(?,?,?,?,?,?)",
                             (f"{campaign_id}:round:{n}", campaign_id, n, match_id,
                              json.dumps(summary, ensure_ascii=False), now_iso()))
                conn.execute("UPDATE campaigns SET state=?, status=?, current_round=?, updated_at=? WHERE id=?",
                             (json.dumps(state, ensure_ascii=False), status, n, now_iso(), campaign_id))
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
        finally:
            self._lock.release()

    def list_campaign_rounds(self, cid):
        rows = self.query("SELECT * FROM campaign_rounds WHERE campaign_id=? ORDER BY round_no", (cid,))
        out = []
        for r in rows:
            d = dict(r)
            d["summary"] = json.loads(d.get("summary") or "{}")
            out.append(d)
        return out

    # ------------------------------------------------------------ v0.5: federation
    def upsert_pairing(self, data: dict):
        data = dict(data)
        data.setdefault("created_at", now_iso())
        self._upsert("lab_pairings", data)

    def list_pairings(self):
        return self._list("lab_pairings", "created_at")

    def get_pairing(self, pid):
        return self._get("lab_pairings", pid)

    def delete_pairing(self, pid):
        self._delete("lab_pairings", pid)

    def queue_envelope(self, pairing_id, match_id, seq, envelope: dict):
        import secrets
        self.execute("INSERT INTO fed_outbox(id,pairing_id,match_id,seq,payload,status,attempts,created_at) "
                     "VALUES(?,?,?,?,?, 'pending', 0, ?)",
                     (f"out_{secrets.token_hex(6)}", pairing_id, match_id, seq,
                      json.dumps(envelope, ensure_ascii=False), now_iso()))

    def pending_envelopes(self, pairing_id, limit=50):
        # v0.7 bug fix: 'failed' envelopes stay queued for retry (the relay
        # promises retries; previously failed rows were silently dropped)
        rows = self.query("SELECT * FROM fed_outbox WHERE pairing_id=? AND "
                          "status IN ('pending','failed') ORDER BY seq LIMIT ?",
                          (pairing_id, limit))
        out = []
        for r in rows:
            d = dict(r)
            d["payload"] = json.loads(d["payload"])
            out.append(d)
        return out

    def mark_envelope(self, out_id, status):
        self.execute("UPDATE fed_outbox SET status=?, attempts=attempts+1 WHERE id=?",
                     (status, out_id))

    def record_inbox(self, remote_lab_id, match_id, seq, envelope: dict,
                     accepted: bool, reason: str = ""):
        import secrets
        self.execute("INSERT INTO fed_inbox(id,remote_lab_id,match_id,seq,payload,accepted,reason,received_at) "
                     "VALUES(?,?,?,?,?,?,?,?)",
                     (f"in_{secrets.token_hex(6)}", remote_lab_id, match_id, seq,
                      json.dumps(envelope, ensure_ascii=False), int(accepted), reason, now_iso()))

    def inbox_seen_seqs(self, remote_lab_id, match_id):
        rows = self.query("SELECT seq FROM fed_inbox WHERE remote_lab_id=? AND match_id=? AND accepted=1",
                          (remote_lab_id, match_id))
        return {int(r["seq"]) for r in rows}

    def list_inbox(self, match_id=None):
        if match_id:
            rows = self.query("SELECT * FROM fed_inbox WHERE match_id=? ORDER BY rowid", (match_id,))
        else:
            rows = self.query("SELECT * FROM fed_inbox ORDER BY rowid DESC LIMIT 200")
        out = []
        for r in rows:
            d = dict(r)
            d["payload"] = json.loads(d.get("payload") or "{}")
            out.append(d)
        return out

    # ------------------------------------------------------------ v0.6: energy
    def create_energy_session(self, data: dict):
        data = dict(data)
        for k in ("config", "report", "sources"):
            if k in data and not isinstance(data[k], str):
                data[k] = json.dumps(data[k], ensure_ascii=False)
        self._upsert("energy_sessions", data)

    def get_energy_session(self, sid):
        r = self._get("energy_sessions", sid)
        if r:
            for k in ("config", "report", "sources"):
                try:
                    r[k] = json.loads(r.get(k) or "{}" if k != "sources" else "[]")
                except Exception:
                    r[k] = {} if k != "sources" else []
        return r

    def update_energy_session(self, sid, fields: dict):
        data = dict(fields)
        for k in ("config", "report", "sources"):
            if k in data and not isinstance(data[k], str):
                data[k] = json.dumps(data[k], ensure_ascii=False)
        data["id"] = sid
        self._upsert("energy_sessions", data)

    def add_energy_samples(self, session_id, samples):
        rows = [(session_id, s.ts, s.watts, getattr(s, "unit", "W"), s.scope,
                 s.source, s.availability, getattr(s, "machine", "default"),
                 getattr(s, "component", "")) for s in samples]
        with self._lock:
            self._conn.executemany(
                "INSERT INTO energy_samples(session_id,ts,watts,unit,scope,source,"
                "availability,machine,component) VALUES(?,?,?,?,?,?,?,?,?)", rows)
            self._conn.commit()

    def energy_session_samples(self, session_id):
        rows = self.query("SELECT * FROM energy_samples WHERE session_id=? ORDER BY ts",
                          (session_id,))
        return [Sample_(r) for r in rows]

    def energy_sessions_for_match(self, match_id):
        return self.query("SELECT * FROM energy_sessions WHERE match_id=? ORDER BY rowid",
                          (match_id,))

    def add_manual_reading(self, source_id, meter_kwh, note=""):
        import secrets
        rid = f"rd_{secrets.token_hex(5)}"
        self.execute("INSERT INTO energy_manual_readings(id,source_id,ts,meter_kwh,note,created_at)"
                     " VALUES(?,?,?,?,?,?)",
                     (rid, source_id, time.time(), float(meter_kwh), note, now_iso()))
        return rid

    def manual_readings(self, source_id):
        rows = self.query("SELECT * FROM energy_manual_readings WHERE source_id=? "
                          "ORDER BY ts", (source_id,))
        return [dict(r) for r in rows]

    def add_hw_sample(self, match_id, data: dict):
        import secrets as _s
        self.execute("INSERT INTO hw_samples(id,match_id,ts,data) VALUES(?,?,?,?)",
                     (f"hw_{_s.token_hex(5)}", match_id or "", time.time(),
                      json.dumps(data, ensure_ascii=False)))

    def hw_samples_for_match(self, match_id, limit=600):
        rows = self.query("SELECT * FROM hw_samples WHERE match_id=? ORDER BY ts DESC LIMIT ?",
                          (match_id, limit))
        out = []
        for r in reversed(rows):
            d = dict(r)
            d["data"] = json.loads(d.get("data") or "{}")
            out.append(d)
        return out

    # ------------------------------------------------------------ v0.6: federation invitations
    def upsert_invitation(self, data: dict):
        data = dict(data)
        data.setdefault("created_at", now_iso())
        for k in ("roles", "agent_selections"):
            if k in data and not isinstance(data[k], str):
                data[k] = json.dumps(data[k], ensure_ascii=False)
        self._upsert("fed_invitations", data)

    def list_invitations(self):
        out = self._list("fed_invitations", "created_at")
        for r in out:
            for k in ("roles", "agent_selections"):
                r[k] = json.loads(r.get(k) or "{}")
        return list(reversed(out))

    def get_invitation(self, iid):
        r = self._get("fed_invitations", iid)
        if r:
            for k in ("roles", "agent_selections"):
                r[k] = json.loads(r.get(k) or "{}")
        return r

    def see_nonce(self, match_id, lab_id, nonce) -> bool:
        """Returns True if the nonce is FRESH (records it); False if replayed."""
        row = self.query_one("SELECT id FROM fed_nonces WHERE match_id=? AND nonce=?",
                             (match_id, nonce))
        if row:
            return False
        self.execute("INSERT INTO fed_nonces(match_id,lab_id,nonce,seen_at) VALUES(?,?,?,?)",
                     (match_id, lab_id, nonce, time.time()))
        return True
    # ------------------------------------------------------------ v0.7: universal participants
    def upsert_participant(self, data: dict):
        data = dict(data)
        for k in ("capabilities",):
            if k in data and not isinstance(data[k], str):
                data[k] = json.dumps(data[k], ensure_ascii=False)
        self._upsert("participants", data)

    def get_participant(self, pid):
        r = self._get("participants", pid)
        if r:
            try:
                r["capabilities"] = json.loads(r.get("capabilities") or "{}")
            except Exception:
                r["capabilities"] = {}
        return r

    def list_participants(self):
        out = []
        for r in self._list("participants", "created_at"):
            try:
                r["capabilities"] = json.loads(r.get("capabilities") or "{}")
            except Exception:
                r["capabilities"] = {}
            out.append(r)
        return list(reversed(out))

    def record_participant_event(self, participant_id, match_id, kind, payload):
        self.execute("INSERT INTO participant_events(participant_id,match_id,kind,payload,ts)"
                     " VALUES(?,?,?,?,?)",
                     (participant_id, match_id or "", kind,
                      json.dumps(payload, ensure_ascii=False), time.time()))

    def participant_events(self, participant_id=None, match_id=None, limit=500):
        sql = "SELECT * FROM participant_events WHERE 1=1"
        args: list = []
        if participant_id:
            sql += " AND participant_id=?"
            args.append(participant_id)
        if match_id:
            sql += " AND match_id=?"
            args.append(match_id)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        rows = self.query(sql, tuple(args))
        out = []
        for r in reversed(rows):
            d = dict(r)
            try:
                d["payload"] = json.loads(d.get("payload") or "{}")
            except Exception:
                d["payload"] = {}
            out.append(d)
        return out




def Sample_(row) -> "object":
    """DB row -> energy Sample object (for metric functions)."""
    from ..energy.providers import Sample
    r = dict(row)
    return Sample(ts=r["ts"], watts=r["watts"], scope=r["scope"],
                  source=r["source"], availability=r["availability"],
                  unit=r.get("unit") or "W", machine=r.get("machine") or "default",
                  component=r.get("component") or "")
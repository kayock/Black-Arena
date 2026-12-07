# Install, Upgrade, and Roll Back — Black Arena v1.1.0

Runtime dependencies: Python 3.9+ standard library only (SQLite WAL mode). Zero third-party pip packages required for production operation.

**IMPORTANT:** Do **not** overwrite a running `v1.0.1` production installation in place without taking a consistent SQLite Backup API snapshot first and confirming qualification gates.

---

## 1. Verify & Unpack Release Archive

```bash
sha256sum -c SHA256SUMS
unzip Black-Arena-1.1.0.zip -d /tmp/black-arena-stage
cd /tmp/black-arena-stage/Black-Arena-1.1.0
python3 -m black_arena version   # expects: Kayock Black Arena 1.1.0 (Meridian engine)
```

---

## 2. Side-by-Side Qualification / Upgrade Rehearsal (Zero Impact to Live v1.0.1)

1. Take an online SQLite Backup API snapshot (never `cp` a live WAL database file directly):
   ```bash
   python3 -c '
   import sqlite3, os
   os.makedirs("/tmp/ba_v110_data", exist_ok=True)
   src = sqlite3.connect("/home/kayock/Applications/Black-Arena/data/black_arena.db")
   dst = sqlite3.connect("/tmp/ba_v110_data/black_arena.db")
   src.backup(dst)
   print(dst.execute("PRAGMA integrity_check").fetchone())
   dst.close(); src.close()
   '
   ```
2. Start `v1.1.0` on an alternate port against the backup data directory:
   ```bash
   BLACK_ARENA_DATA=/tmp/ba_v110_data BLACK_ARENA_PORT=18787 bash start.sh
   ```
   Schema v9/v10 automatically migrates additively to `PRAGMA user_version = 11` (`idempotency_records` added; all historical matches, events, scores, endpoints, seasons, tournaments, campaigns, and settings preserved).
3. Verify health and historical match replay (`match_ead580242b3764bb` should verify cleanly):
   ```bash
   python3 -c '
   import json, urllib.request
   print(urllib.request.urlopen("http://127.0.0.1:18787/api/health").read().decode())
   print(urllib.request.urlopen("http://127.0.0.1:18787/api/matches/match_ead580242b3764bb/replay?states=0").read().decode())
   '
   ```
4. Stop the rehearsal server when finished:
   ```bash
   BLACK_ARENA_DATA=/tmp/ba_v110_data bash stop.sh
   ```

---

## 3. Production Cutover Procedure (When Approved by Eric)

1. **Back up the live installation and database first**:
   ```bash
   BACKUP_DIR="/home/kayock/Backups/black-arena-$(date +%Y%m%d_%H%M%S)"
   mkdir -p "$BACKUP_DIR"
   python3 -c "
   import sqlite3
   src = sqlite3.connect('/home/kayock/Applications/Black-Arena/data/black_arena.db')
   dst = sqlite3.connect('$BACKUP_DIR/black_arena.db')
   src.backup(dst)
   assert dst.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
   dst.close(); src.close()
   "
   cp -a /home/kayock/Applications/Black-Arena "$BACKUP_DIR/app-v1.0.1"
   cp -a /home/kayock/.config/black-arena "$BACKUP_DIR/config-v1.0.1"
   cp -a /home/kayock/.config/systemd/user/black-arena-lan.service "$BACKUP_DIR/"
   ```
2. **Stop live `v1.0.1` cleanly**:
   ```bash
   systemctl --user stop black-arena-lan.service
   cd /home/kayock/Applications/Black-Arena && bash stop.sh
   ```
3. **Deploy `v1.1.0` code while keeping `/home/kayock/Applications/Black-Arena/data` intact**:
   - Extract `Black-Arena-1.1.0` code into `/home/kayock/Applications/Black-Arena` (preserving `./data/`).
   - Confirm `python3 -m black_arena version` reports `1.1.0`.
4. **Provision scoped LAN authorization secret (never store in git/docs)**:
   ```bash
   mkdir -p /home/kayock/.config/black-arena
   python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > /home/kayock/.config/black-arena/lan_token
   chmod 600 /home/kayock/.config/black-arena/lan_token
   cat > /home/kayock/.config/black-arena/lan.env <<'EOF'
   BLACK_ARENA_APP_ROOT=/home/kayock/Applications/Black-Arena
   BLACK_ARENA_LAN_HOST=10.0.0.202
   BLACK_ARENA_LAN_PORT=8787
   BLACK_ARENA_UPSTREAM=http://127.0.0.1:8787
   BLACK_ARENA_LAN_CLIENTS=10.0.0.104,10.0.0.202
   BLACK_ARENA_LAN_HOSTS=10.0.0.202:8787,10.0.0.202
   BLACK_ARENA_LAN_TOKEN_FILE=/home/kayock/.config/black-arena/lan_token
   BLACK_ARENA_LAN_AUDIT_FILE=/home/kayock/.config/black-arena/lan_audit.jsonl
   EOF
   chmod 600 /home/kayock/.config/black-arena/lan.env
   cp deploy/lan_proxy.py /home/kayock/.config/black-arena/lan_proxy.py
   cp deploy/black-arena-lan.service /home/kayock/.config/systemd/user/black-arena-lan.service
   systemctl --user daemon-reload
   ```
5. **Start loopback app & scoped LAN proxy**:
   ```bash
   cd /home/kayock/Applications/Black-Arena && bash start.sh
   systemctl --user start black-arena-lan.service
   ```
6. **Provide `/home/kayock/.config/black-arena/lan_token` securely out-of-band** for Windows Samwise MCP Bridge (`BLACK_ARENA_LAN_TOKEN`).

---

## 4. Rollback Procedure to v1.0.1

1. Stop `v1.1.0` and the LAN proxy:
   ```bash
   systemctl --user stop black-arena-lan.service
   cd /home/kayock/Applications/Black-Arena && bash stop.sh
   ```
2. Restore the `v1.0.1` application & LAN proxy config from `$BACKUP_DIR`:
   ```bash
   rm -rf /home/kayock/Applications/Black-Arena
   cp -a "$BACKUP_DIR/app-v1.0.1" /home/kayock/Applications/Black-Arena
   cp -a "$BACKUP_DIR/config-v1.0.1/lan_proxy.py" /home/kayock/.config/black-arena/lan_proxy.py
   cp -a "$BACKUP_DIR/black-arena-lan.service" /home/kayock/.config/systemd/user/black-arena-lan.service
   systemctl --user daemon-reload
   ```
3. Verify SQLite integrity on `data/black_arena.db` (or restore `$BACKUP_DIR/black_arena.db` via SQLite `.backup` if reverting new `v1.1.0` rows is desired — note `v1.1.0` only adds the `idempotency_records` table and leaves existing tables compatible with `v1.0.1`):
   ```bash
   python3 -c 'import sqlite3; c=sqlite3.connect("/home/kayock/Applications/Black-Arena/data/black_arena.db"); print(c.execute("PRAGMA integrity_check").fetchone())'
   ```
4. Start `v1.0.1` and the read-only LAN proxy:
   ```bash
   cd /home/kayock/Applications/Black-Arena && bash start.sh
   systemctl --user start black-arena-lan.service
   ```

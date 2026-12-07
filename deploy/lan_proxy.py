#!/usr/bin/env python3
"""Scoped operational LAN proxy entrypoint for Black Arena v1.1.0.

Configure via environment variables (typically stored in
~/.config/black-arena/lan.env with mode 0600, NEVER committed to source control):
  BLACK_ARENA_APP_ROOT=/home/kayock/Applications/Black-Arena
  BLACK_ARENA_LAN_HOST=10.0.0.202
  BLACK_ARENA_LAN_PORT=8787
  BLACK_ARENA_UPSTREAM=http://127.0.0.1:8787
  BLACK_ARENA_LAN_CLIENTS=10.0.0.104,10.0.0.202
  BLACK_ARENA_LAN_HOSTS=10.0.0.202:8787,10.0.0.202
  BLACK_ARENA_LAN_TOKEN_FILE=/home/kayock/.config/black-arena/lan_token
  BLACK_ARENA_LAN_AUDIT_FILE=/home/kayock/.config/black-arena/lan_audit.jsonl
"""

from __future__ import annotations

import os
import signal
import sys
import threading

APP_ROOT = os.environ.get("BLACK_ARENA_APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

from black_arena.server.lan_proxy import create_lan_proxy  # noqa: E402


def main() -> int:
    host = os.environ.get("BLACK_ARENA_LAN_HOST", "10.0.0.202")
    port = int(os.environ.get("BLACK_ARENA_LAN_PORT", "8787"))
    upstream = os.environ.get("BLACK_ARENA_UPSTREAM", "http://127.0.0.1:8787")
    httpd = create_lan_proxy(listen_host=host, listen_port=port, upstream_url=upstream)

    def _stop(signum, frame):
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    print(f"[black-arena-lan] scoped operational proxy {host}:{port} -> {upstream}", flush=True)
    try:
        httpd.serve_forever(poll_interval=0.2)
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

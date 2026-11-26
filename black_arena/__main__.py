"""Application entry point.

    python -m black_arena serve --host 127.0.0.1 --port 8787
    python -m black_arena init          # initialize database + seed builtin content
    python -m black_arena version
"""

import argparse
import os
import signal
import sys

from . import __version__, APP_NAME, ENGINE_NAME
from .storage.db import Database
from .storage.seed import seed_builtin_content
from .server.http import AppContext, serve
from .server.sse import SSEHub
from .engine.actions import load_plugins


def app_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def data_dir(args) -> str:
    d = args.data_dir or os.environ.get("BLACK_ARENA_DATA") or os.path.join(app_root(), "data")
    os.makedirs(d, exist_ok=True)
    return d


def build_context(args) -> tuple:
    d = data_dir(args)
    db = Database(os.path.join(d, "black_arena.db"))
    seed_builtin_content(db, app_root())
    plugins = load_plugins(os.path.join(app_root(), "plugins"))
    frontend = os.path.join(app_root(), "frontend")
    hub = SSEHub()
    ctx = AppContext(db, frontend, hub, __version__)
    ctx.plugin_files = plugins
    return ctx, d


def recover_interrupted(db) -> int:
    """Phase 1: interrupted-match recovery. Matches left 'running'/'paused' by a
    crash or restart are marked 'interrupted'; the operator can resume them and
    the event chain continues from the persisted checkpoint."""
    n = 0
    for m in db.list_matches():
        if m["status"] in ("running", "paused"):
            db.update_match(m["id"], {"status": "interrupted"})
            n += 1
    return n


def cmd_serve(args):
    ctx, d = build_context(args)
    recovered = recover_interrupted(ctx.db)
    if recovered:
        print(f"  recovery:       {recovered} interrupted match(es) marked for resume", flush=True)
    host = args.host or os.environ.get("BLACK_ARENA_HOST", "127.0.0.1")
    port = int(args.port or os.environ.get("BLACK_ARENA_PORT", "8787"))

    pid_path = os.path.join(d, "server.pid")
    with open(pid_path, "w") as f:
        f.write(str(os.getpid()))
    log_path = os.path.join(d, "server.log")

    def _shutdown(signum, frame):
        print(f"[black-arena] signal {signum}, shutting down", flush=True)
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    httpd = serve(ctx, host, port)
    print(f"[{APP_NAME}] v{__version__} ({ENGINE_NAME} engine)", flush=True)
    print(f"  command center: http://{host}:{port}", flush=True)
    print(f"  data dir:       {d}", flush=True)
    if getattr(ctx, "plugin_files", None):
        print(f"  plugins loaded: {ctx.plugin_files}", flush=True)
    print(f"  logs:           {log_path}", flush=True)
    try:
        httpd.serve_forever(poll_interval=0.2)
    except SystemExit:
        pass
    finally:
        httpd.server_close()
        try:
            os.remove(pid_path)
        except OSError:
            pass
        ctx.db.close()


def cmd_init(args):
    ctx, d = build_context(args)
    n_ep = len(ctx.db.list_endpoints())
    n_ag = len(ctx.db.list_agents())
    n_sc = len(ctx.db.list_scenarios())
    print(f"[black-arena] database initialized at {d}")
    print(f"  endpoints: {n_ep}  agent templates: {n_ag}  scenarios: {n_sc}")
    ctx.db.close()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="black-arena",
                                 description=f"{APP_NAME} — {ENGINE_NAME} arena engine")
    ap.add_argument("command", nargs="?", default="serve",
                    choices=["serve", "init", "version"])
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", default=None)
    ap.add_argument("--data-dir", default=None)
    args = ap.parse_args(argv)

    if args.command == "version":
        print(f"{APP_NAME} {__version__} ({ENGINE_NAME} engine)")
        return 0
    if args.command == "init":
        cmd_init(args)
        return 0
    cmd_serve(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())

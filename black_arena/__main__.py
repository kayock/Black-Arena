"""Application entry point.

    python -m black_arena serve --host 127.0.0.1 --port 8787
    python -m black_arena init          # initialize database + seed builtin content
    python -m black_arena version
"""

import argparse
import os
import signal
import sys
import threading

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
    # Hold a process-scoped advisory lock for the entire server lifetime.
    # The lock file is never unlinked: doing so could split lock ownership.
    import fcntl
    d = data_dir(args)
    with open(os.path.join(d, "server.lock"), "a") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Black Arena data directory already has an active server")
        _serve_owned(args, d)


def _serve_owned(args, d):
    host = args.host or os.environ.get("BLACK_ARENA_HOST", "127.0.0.1")
    port = int(args.port or os.environ.get("BLACK_ARENA_PORT", "8787"))

    pid_path = os.path.join(d, "server.pid")
    log_path = os.path.join(d, "server.log")

    # D19 (v0.8.5): graceful shutdown ordering. The signal handler only starts
    # an ordered teardown in a helper thread; the main thread exits its serve
    # loop normally and closes the database in its `finally` AFTER every
    # writer has finished:
    #   1. stop/drain match runners (each runner persists recoverable state
    #      and drains its inference workers with a bounded wait)
    #   2. wait briefly for in-flight HTTP handler threads
    #   3. stop accepting requests (httpd.shutdown → serve_forever returns)
    #   4. the main thread's finally closes the database — writers are done.
    # The old build raised SystemExit from the signal handler, which tore the
    # process down mid-write (conductor threads then wrote into a closed
    # database — visible even in the v0.8.4 test suite as
    # "Cannot operate on a closed database").
    shutting_down = {"flag": False}

    def _shutdown(signum, frame):
        if shutting_down["flag"]:
            return
        shutting_down["flag"] = True
        print(f"[black-arena] signal {signum}, shutting down gracefully", flush=True)
        threading.Thread(target=_do_shutdown, daemon=True).start()

    def _do_shutdown():
        ctx.shutting_down.set()
        try:
            with ctx.tournament_lock:
                tournaments = list(ctx.tournament_workers.values())
            for worker in tournaments:
                try:
                    worker.stop()
                except Exception as exc:
                    print(f"[black-arena] tournament stop failed: {exc}", flush=True)
            with ctx.runner_lock:
                runners = list(ctx.runners.values())
            report = []
            for r in runners:
                try:
                    report.append(r.shutdown_drain(timeout=5.0))
                except Exception as exc:
                    print(f"[black-arena] runner drain failed: {exc}", flush=True)
            for worker in tournaments:
                if worker.thread and worker.thread.is_alive():
                    worker.thread.join(timeout=5.0)
            stopped = sum(1 for r in report if r.get("thread_stopped"))
            print(f"[black-arena] stopped {stopped}/{len(runners)} match runner(s)",
                  flush=True)
            stuck = sum(r.get("abandoned_threads", 0) for r in report)
            if stuck:
                print(f"[black-arena] {stuck} inference worker(s) still running",
                      flush=True)
        finally:
            # Always release serve_forever, even if a drain fails.
            httpd.shutdown()

    ctx, _ = build_context(args)
    try:
        httpd = serve(ctx, host, port)
    except BaseException:
        ctx.db.close()
        raise
    try:
        recovered = recover_interrupted(ctx.db)
        if recovered:
            print(f"  recovery:       {recovered} interrupted match(es) marked for resume", flush=True)
        tmp_pid = pid_path + "." + str(os.getpid())
        with open(tmp_pid, "w") as f:
            f.write(str(os.getpid()))
        os.replace(tmp_pid, pid_path)
    except BaseException:
        httpd.server_close()
        ctx.db.close()
        raise
    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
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
        # Do not close handles beneath a writer that did not drain in time.
        # Process exit closes them; a forced stop cannot promise persistence.
        # The accept loop has exited; no new request workers can be registered.
        active_requests = httpd.wait_for_requests(timeout=3.0)
        with ctx.runner_lock:
            active_writers = [r for r in ctx.runners.values() if r._thread and r._thread.is_alive()]
        with ctx.tournament_lock:
            active_tournaments = [w for w in ctx.tournament_workers.values() if w.thread and w.thread.is_alive()]
        with ctx.research_lock:
            active_research = bool(ctx.research_active)
        if not active_writers and not active_tournaments and not active_research and not active_requests:
            ctx.db.close()
        else:
            print("[black-arena] writers still active; recovery may be required", flush=True)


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

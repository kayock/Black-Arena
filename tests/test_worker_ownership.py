"""Worker draining must not wait on other matches or forget live workers."""
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from black_arena.server.conductor import MatchRunner


def test_drain_isolates_workers_and_retains_live_registry():
    release = threading.Event()
    started = threading.Event()
    runner = SimpleNamespace(_workers=[], _workers_lock=threading.Lock(),
                             _worker_prefix="inference-audit-own-")
    other = ThreadPoolExecutor(max_workers=1, thread_name_prefix="inference-audit-other-")
    own = ThreadPoolExecutor(max_workers=1, thread_name_prefix=runner._worker_prefix)

    def blocked():
        started.set()
        release.wait(10)

    try:
        other.submit(blocked)
        assert started.wait(3)
        report = MatchRunner.drain_workers(runner, timeout=0)
        assert report == {"workers_shutdown": 0, "abandoned_threads": 0}
        started.clear()
        future = own.submit(blocked)
        assert started.wait(3)
        runner._workers.append(own)
        report = MatchRunner.drain_workers(runner, timeout=0)
        assert report == {"workers_shutdown": 1, "abandoned_threads": 1}
        assert runner._workers == [own]
        report = MatchRunner.drain_workers(runner, timeout=0)
        assert report["abandoned_threads"] == 1
        release.set()
        future.result(timeout=3)
    finally:
        release.set()
        own.shutdown(wait=True)
        other.shutdown(wait=True)

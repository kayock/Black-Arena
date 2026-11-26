"""Server-sent events hub for live updates.

Each SSE subscriber holds a small queue; the conductor's broadcast callback
fans events out. A heartbeat keeps connections alive. Standard-library only.
"""

import json
import queue
import threading
import time


class SSEHub:
    def __init__(self, heartbeat_seconds: float = 15.0):
        self._subs: dict = {}       # sub_id -> (queue, match_filter or None)
        self._lock = threading.Lock()
        self._next = 0
        self.heartbeat_seconds = heartbeat_seconds

    def subscribe(self, match_id=None) -> "Subscription":
        with self._lock:
            self._next += 1
            sub = Subscription(self._next, match_id, self)
            self._subs[self._next] = sub
            return sub

    def unsubscribe(self, sub: "Subscription"):
        with self._lock:
            self._subs.pop(sub.sub_id, None)

    def broadcast(self, event: dict):
        with self._lock:
            subs = list(self._subs.values())
        for sub in subs:
            if sub.match_id and event.get("match_id") and event["match_id"] != sub.match_id:
                continue
            sub.push(event)

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subs)


class Subscription:
    def __init__(self, sub_id: int, match_id, hub: "SSEHub"):
        self.sub_id = sub_id
        self.match_id = match_id
        self._hub = hub
        self.q = queue.Queue(maxsize=1000)

    def push(self, event: dict):
        try:
            self.q.put_nowait(event)
        except queue.Full:
            pass

    def stream(self):
        """Generator yielding SSE-formatted chunks until the client disconnects."""
        try:
            yield b":connected\n\n"
            last_beat = time.monotonic()
            while True:
                try:
                    event = self.q.get(timeout=1.0)
                except queue.Empty:
                    event = None
                now = time.monotonic()
                if event is not None:
                    data = json.dumps(event, ensure_ascii=False)
                    yield (f"event: arena\ndata: {data}\n\n").encode("utf-8")
                    last_beat = now
                elif now - last_beat > self._hub.heartbeat_seconds:
                    yield b":heartbeat\n\n"
                    last_beat = now
        finally:
            self._hub.unsubscribe(self)

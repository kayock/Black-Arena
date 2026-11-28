"""Server-sent events hub for live updates (v0.8.5, D13).

Each SSE subscriber holds a small bounded queue; the conductor's broadcast
callback fans events out. A heartbeat keeps connections alive.
Standard-library only.

Reliability model (D13):
- Witness events carry a persisted, monotonic per-match `seq`. That seq IS the
  event sequence identifier — the authoritative record lives in SQLite, so a
  reconnecting client passes `since=<seq>` and the HTTP layer replays the
  missed events from the database before live delivery resumes.
- Queue overflow no longer silently loses events: the oldest queued event is
  dropped to keep the newest, the subscriber tracks the loss, and a named
  `gap` event tells the client to refetch the missed range via REST.
- Duplicates from the replay window are filtered by seq server-side AND
  deduplicated client-side.
"""

import json
import queue
import threading
import time


class SSEHub:
    def __init__(self, heartbeat_seconds: float = 15.0):
        self._subs: dict = {}       # sub_id -> Subscription
        self._lock = threading.Lock()
        self._next = 0
        self.heartbeat_seconds = heartbeat_seconds

    def subscribe(self, match_id=None, since_seq=None) -> "Subscription":
        with self._lock:
            self._next += 1
            sub = Subscription(self._next, match_id, self, since_seq=since_seq)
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
    def __init__(self, sub_id: int, match_id, hub: "SSEHub", since_seq=None):
        self.sub_id = sub_id
        self.match_id = match_id
        self._hub = hub
        self.q = queue.Queue(maxsize=1000)
        self._dropped = 0                 # events lost to overflow (reported, never silent)
        self._state_lock = threading.Lock()
        self._last_sent = since_seq       # witness seq already delivered to this client

    def advance(self, seq):
        with self._state_lock:
            self._last_sent = max(self._last_sent or 0, seq)

    def push(self, event: dict):
        with self._state_lock:
            self._push(event)

    def _push(self, event: dict):
        seq = event.get("seq")
        if (self._last_sent is not None and self.match_id
                and isinstance(seq, int) and seq <= self._last_sent):
            return                        # replay-window duplicate — filtered
        try:
            self.q.put_nowait(event)
        except queue.Full:
            # bounded queue: keep the newest evidence, count the loss, and let
            # the stream report a gap so the client can refetch (D13)
            try:
                self.q.get_nowait()
            except queue.Empty:
                pass
            try:
                self.q.put_nowait(event)
            except queue.Full:
                pass
            self._dropped += 1

    def _sse_frame(self, event_name: str, data: dict) -> bytes:
        return (f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                ).encode("utf-8")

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
                    with self._state_lock:
                        dropped, self._dropped = self._dropped, 0
                        seq = event.get("seq")
                        duplicate = (self.match_id and isinstance(seq, int)
                                     and seq <= (self._last_sent or 0))
                        if self.match_id and isinstance(seq, int) and not duplicate:
                            self._last_sent = seq
                    if dropped:
                        yield self._sse_frame("gap", {
                            "match_id": self.match_id, "dropped": dropped,
                            "note": "events were lost to queue overflow — refetch "
                                    "the missed range from the persisted Witness log"})
                    if duplicate:
                        continue
                    yield self._sse_frame("arena", event)
                    last_beat = now
                elif now - last_beat > self._hub.heartbeat_seconds:
                    yield b":heartbeat\n\n"
                    last_beat = now
        finally:
            self._hub.unsubscribe(self)

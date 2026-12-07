"""HTTP shutdown tracks only the server's own accepted requests."""
import socket
import threading
from http.server import BaseHTTPRequestHandler
from unittest.mock import patch

import pytest

from black_arena.server.http import Server


def test_request_tracking_isolated_and_waits_for_handler():
    entered = threading.Event()
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            entered.set()
            release.wait(10)
            self.send_response(200)
            self.end_headers()

    server = Server(("127.0.0.1", 0), Handler)
    other = Server(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        with socket.create_connection(server.server_address, timeout=3) as client:
            client.sendall(b"GET / HTTP/1.0\r\n\r\n")
            assert entered.wait(3)
            assert server.wait_for_requests(0) == 1
            assert other.wait_for_requests(0) == 0
            server.shutdown()
            assert server.wait_for_requests(0) == 1
            release.set()
            assert server.wait_for_requests(3) == 0
    finally:
        release.set()
        server.shutdown()
        worker.join(3)
        server.server_close()
        other.server_close()


def test_failed_request_thread_start_does_not_leave_tracking_entry():
    server = Server(("127.0.0.1", 0), BaseHTTPRequestHandler)
    try:
        with socket.socket() as request:
            with patch("threading.Thread.start", side_effect=RuntimeError("start failed")):
                with pytest.raises(RuntimeError, match="start failed"):
                    server.process_request(request, ("127.0.0.1", 1))
            assert server.wait_for_requests(0) == 0
    finally:
        server.server_close()

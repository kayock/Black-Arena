"""Regression coverage for fixture startup and cleanup failures."""
from unittest.mock import patch

import pytest

from tests import mocks


def test_partial_fixture_startup_closes_started_server():
    original = mocks._make_server
    started = []

    def fail_second(*args, **kwargs):
        if started:
            raise OSError('fixture bind failed')
        server, url = original(*args, **kwargs)
        started.append(server)
        return server, url

    try:
        with patch('tests.mocks._make_server', side_effect=fail_second):
            with pytest.raises(OSError, match='fixture bind failed'):
                mocks.FakeInferenceWorld().__enter__()
        assert started[0].socket.fileno() == -1
    finally:
        for server in started:
            if server.socket.fileno() != -1:
                server.shutdown()
                server.server_close()


def test_fixture_cleanup_closes_other_servers_after_failure():
    world = mocks.FakeInferenceWorld().__enter__()
    servers = (world.openai, world.ollama, world.broken, world.slow)
    shutdown = world.slow.shutdown

    def fail_after_stop():
        shutdown()
        raise RuntimeError('shutdown failed')

    try:
        with patch.object(world.slow, 'shutdown', side_effect=fail_after_stop):
            with pytest.raises(RuntimeError, match='shutdown failed'):
                world.__exit__()
        assert all(server.socket.fileno() == -1 for server in servers)
    finally:
        for server in servers:
            if server.socket.fileno() != -1:
                server.shutdown()
                server.server_close()


def test_fixture_thread_start_failure_closes_listener():
    original = mocks.ThreadingHTTPServer
    started = []

    def record_server(*args, **kwargs):
        server = original(*args, **kwargs)
        started.append(server)
        return server

    try:
        with patch('tests.mocks.ThreadingHTTPServer', side_effect=record_server):
            with patch('tests.mocks.threading.Thread.start', side_effect=RuntimeError('thread start failed')):
                with pytest.raises(RuntimeError, match='thread start failed'):
                    mocks._make_server(mocks.FakeOpenAIHandler)
        assert started[0].socket.fileno() == -1
    finally:
        for server in started:
            server.server_close()

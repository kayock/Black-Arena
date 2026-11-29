"""Linux process ownership regression tests; only test-owned processes."""
import os
import json
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from black_arena.process_guard import check

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"),
                               reason="Linux procfs ownership checks")


def test_invalid_and_unrelated_pid(tmp_path):
    for pid in ("", "-1", "0", "1", "abc"):
        assert check(pid, str(ROOT), str(tmp_path)) == 2
    assert check(str(os.getpid()), str(ROOT), str(tmp_path)) == 2


def test_stop_refuses_unrelated_process(tmp_path):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        (tmp_path / "server.pid").write_text(str(child.pid))
        env = dict(os.environ, BLACK_ARENA_DATA=str(tmp_path))
        result = subprocess.run(["bash", str(ROOT / "stop.sh")], env=env,
                                capture_output=True, text=True, timeout=10)
        assert result.returncode != 0
        assert child.poll() is None
        assert (tmp_path / "server.pid").exists()
        assert "ownership uncertain" in result.stderr
        result = subprocess.run(["bash", str(ROOT / "start.sh")], env=env,
                                capture_output=True, text=True, timeout=10)
        assert result.returncode != 0
        assert child.poll() is None
    finally:
        child.terminate()
        child.wait(timeout=10)


def test_actual_server_ownership_and_stop(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    child = subprocess.Popen([sys.executable, "-m", "black_arena", "serve",
                              "--host", "127.0.0.1", "--port", str(port),
                              "--data-dir", str(tmp_path)],
                             cwd=ROOT, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            assert child.poll() is None
            try:
                with urllib.request.urlopen(
                        "http://127.0.0.1:%s/api/health" % port, timeout=1) as response:
                    if response.status == 200:
                        assert json.load(response)["pid"] == child.pid
                        break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("test server did not become healthy")
        assert check(str(child.pid), str(ROOT), str(tmp_path)) == 0
        assert check(str(child.pid), str(ROOT), str(tmp_path / "other")) == 2
        original_pid = (tmp_path / "server.pid").read_text()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            other_port = sock.getsockname()[1]
        rival = subprocess.run([sys.executable, "-m", "black_arena", "serve",
                                "--host", "127.0.0.1", "--port", str(other_port),
                                "--data-dir", str(tmp_path)],
                               cwd=ROOT, capture_output=True, text=True, timeout=15)
        assert rival.returncode != 0
        assert child.poll() is None
        assert (tmp_path / "server.pid").read_text() == original_pid
        with urllib.request.urlopen(
                "http://127.0.0.1:%s/api/health" % port, timeout=2) as response:
            assert json.load(response)["pid"] == child.pid
        env = dict(os.environ, BLACK_ARENA_DATA=str(tmp_path))
        result = subprocess.run(["bash", str(ROOT / "stop.sh")], env=env,
                                capture_output=True, text=True, timeout=40)
        assert result.returncode == 0, result.stderr
        assert child.wait(timeout=10) == 0
        assert not (tmp_path / "server.pid").exists()
        assert check(str(child.pid), str(ROOT), str(tmp_path)) == 1
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)

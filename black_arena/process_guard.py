#!/usr/bin/env python3
"""Validate a Linux PID against the application's command and data directory.

Exit 0: matching live Black Arena process.
Exit 1: absent or exited process.
Exit 2: ownership cannot be established; never signal this process.
"""
import os
import sys


def check(pid, root, data):
    if not pid.isascii() or not pid.isdecimal() or int(pid) <= 1:
        return 2
    proc = "/proc/" + pid
    try:
        with open(proc + "/stat", encoding="utf-8") as fh:
            if fh.read().rsplit(")", 1)[1].split()[0] == "Z":
                return 1
        with open(proc + "/cmdline", "rb") as fh:
            argv = [os.fsdecode(x) for x in fh.read().split(b"\0") if x]
        cwd = os.readlink(proc + "/cwd")
        with open(proc + "/environ", "rb") as fh:
            env = dict(x.split(b"=", 1) for x in fh.read().split(b"\0") if b"=" in x)
    except FileNotFoundError:
        return 1
    except (OSError, ValueError, IndexError):
        return 2
    if os.path.realpath(cwd) != os.path.realpath(root):
        return 2
    if len(argv) < 4 or argv[1:4] != ["-m", "black_arena", "serve"]:
        return 2
    actual = os.fsdecode(env.get(b"BLACK_ARENA_DATA", b"")) or os.path.join(root, "data")
    if "--data-dir" in argv:
        idx = argv.index("--data-dir")
        if idx + 1 >= len(argv):
            return 2
        actual = argv[idx + 1]
    actual = os.path.realpath(os.path.join(cwd, actual))
    return 0 if actual == os.path.realpath(data) else 2


if __name__ == "__main__":
    sys.exit(check(*sys.argv[1:]))

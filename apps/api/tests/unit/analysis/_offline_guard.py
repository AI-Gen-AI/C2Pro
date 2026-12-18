"""Hard offline guard: any network, subprocess, pip or model auto-download attempt raises AssertionError.

Installed as a pytest plugin (`-p _offline_guard`) so it is active BEFORE collection/imports, and idempotently by
test modules. Nothing here can reach a socket, spawn a process, run pip or download a spaCy model.
"""
from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import urllib.request
from unittest import mock

ACTIVE = False
_patches: list[mock._patch] = []


def _deny(*_args: object, **_kwargs: object) -> None:
    raise AssertionError("offline guard: network/subprocess/pip/auto-download is forbidden in these tests")


async def _deny_async(*_args: object, **_kwargs: object) -> None:
    _deny()


def install() -> None:
    global ACTIVE
    if ACTIVE:
        return
    targets = [
        (socket.socket, "connect", _deny), (socket.socket, "connect_ex", _deny),
        (socket, "getaddrinfo", _deny), (socket, "create_connection", _deny),
        (subprocess, "Popen", _deny), (subprocess, "run", _deny), (subprocess, "call", _deny),
        (subprocess, "check_call", _deny), (subprocess, "check_output", _deny),
        (os, "system", _deny), (os, "popen", _deny), (os, "execv", _deny), (os, "execvp", _deny),
        (os, "posix_spawn", _deny), (os, "fork", _deny),
        (asyncio, "create_subprocess_exec", _deny_async), (asyncio, "create_subprocess_shell", _deny_async),
        (urllib.request, "urlopen", _deny),
    ]
    for obj, name, replacement in targets:
        if hasattr(obj, name):
            patcher = mock.patch.object(obj, name, replacement)
            patcher.start()
            _patches.append(patcher)
    ACTIVE = True


def uninstall() -> None:
    global ACTIVE
    while _patches:
        _patches.pop().stop()
    ACTIVE = False


# pytest plugin hooks (active when loaded with `-p _offline_guard`)
install()


def pytest_unconfigure(config: object) -> None:  # noqa: ARG001
    uninstall()

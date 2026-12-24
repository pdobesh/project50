"""No network for the replay, the gate and the release check (owner's decision of 2026-12-24).

forbid_network() makes every connection and every name lookup of this process fail, whichever library
tries it. A library may therefore import boto3 (the agent core of Brief 7 uses Strands, which does), but
a call to AWS cannot leave: a client can be made, and its first request ends in NetworkForbidden.

It is a Python audit hook, so it cannot be removed again in the same process. Loopback stays open,
because asyncio on Windows builds its event loop on a local socket pair. Two ways around the hook are
closed as well: proxies are switched off (one on loopback would carry a request out), and asyncio on
Windows uses the selector loop, because the default loop connects without an audit event.

Not covered, and not used by the replay: native sockets of the package awscrt, and child processes. The
only children started here are git and tools/release_agent.py, which calls this itself.
"""

from __future__ import annotations

import asyncio
import os
import sys

LOOPBACK = {"127.0.0.1", "::1", "localhost"}
WITH_ADDRESS = {"socket.connect", "socket.sendto", "socket.sendmsg"}  # arguments: the socket, the address
WITH_HOST = {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"}  # first argument: the host
_installed = False


class NetworkForbidden(BaseException):
    """Not an Exception: a library that retries or swallows errors must not hide the attempt."""


def _refuse(event: str, args: tuple) -> None:
    if event in WITH_ADDRESS:
        address = args[1]
        if not isinstance(address, tuple):  # a Unix socket path, or a connected socket without an address
            return
        host = address[0]
    elif event in WITH_HOST:
        host = args[0]
    else:
        return
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if host is not None and host not in LOOPBACK:
        raise NetworkForbidden(f"{event} to {host!r}: the replay, the gate and the release check use no network")


def forbid_network() -> None:
    global _installed
    if not _installed:
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = "*"
        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        sys.addaudithook(_refuse)
        _installed = True

"""evals/offline.py. The hook cannot be removed, so every test runs it in a process of its own."""

from __future__ import annotations

import re
import subprocess
import sys

import pytest

from evals.config_hash import ROOT

START = "from evals import offline; offline.forbid_network(); import socket\n"


def run(code):
    # The child writes in the locale encoding even when pytest runs in UTF-8 mode (-X utf8 is not inherited),
    # and a traceback can hold a non-ASCII path. Everything asserted is ASCII, so other bytes may be replaced.
    return subprocess.run([sys.executable, "-c", START + code], cwd=ROOT, capture_output=True, encoding="utf-8",
                          errors="replace", timeout=60)


@pytest.mark.parametrize("call", [
    "socket.create_connection(('192.0.2.1', 443), timeout=1)",
    "socket.socket().connect(('192.0.2.1', 443))",
    "socket.socket(type=socket.SOCK_DGRAM).sendto(b'x', ('192.0.2.1', 53))",
    "socket.getaddrinfo('sts.eu-north-1.amazonaws.com', 443)",
    "socket.gethostbyname('sts.eu-north-1.amazonaws.com')",
    "__import__('urllib.request').request.urlopen('http://192.0.2.1/', timeout=1)",
    "import asyncio; asyncio.run(asyncio.wait_for(asyncio.open_connection('192.0.2.1', 443), 2))",
])
def test_nothing_leaves_and_no_library_can_swallow_it(call):
    done = run(f"try:\n    {call}\nexcept Exception:\n    print('swallowed')")
    assert done.returncode != 0 and "NetworkForbidden" in done.stderr and "swallowed" not in done.stdout


def test_an_event_loop_still_works():
    done = run("import asyncio\nasync def f():\n    await asyncio.sleep(0)\n    print('ran')\nasyncio.run(f())")
    assert (done.returncode, done.stdout.strip()) == (0, "ran"), done.stderr


def test_a_proxy_on_this_computer_is_not_used():
    done = run("import os, urllib.request\nos.environ['HTTP_PROXY'] = 'http://127.0.0.1:9'\n"
               "urllib.request.urlopen('http://192.0.2.1/', timeout=1)")
    assert "NetworkForbidden" in done.stderr


@pytest.mark.parametrize("path", ["tools/replay.py", "tools/release_agent.py", "evals/ci.py"])
def test_the_commands_forbid_the_network_before_they_import_the_project(path):
    """Neither at the top of the file nor in the function that calls the guard, before that call."""
    before = (ROOT / path).read_text(encoding="utf-8").split("offline.forbid_network()", 1)[0]
    project = r"(?:from|import) +((?:agent|evals|gateway|rl_common|tools)\b.*)$"
    block = before[before.rindex("\ndef "):] if "\ndef " in before else ""
    imports = re.findall("^" + project, before, re.M) + re.findall(r"^\s+" + project, block, re.M)
    assert imports == ["evals import offline"]

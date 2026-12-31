"""Regression tests for the Monty sandbox boundary itself.

These pin down what a tenant script cannot reach: no filesystem, no blocked modules, no
object-graph escape, no SSRF to metadata/loopback, and the CPU/memory/call caps still bite.
If a Monty upgrade quietly reopens one of these, these tests catch it before a tenant script does.
"""
import pytest

from kairon.exceptions import AppException
from kairon.shared.pyscript import monty_backend as mb


def _blocked(source, timeout=5, match=None):
    with pytest.raises(AppException, match=match) as exc:
        mb.run(source, {}, timeout=timeout)
    return str(exc.value)


@pytest.mark.parametrize("module", [
    "subprocess", "ctypes", "pickle", "marshal", "socket", "threading",
    "multiprocessing", "signal", "resource", "gc", "zlib", "gzip",
])
def test_blocked_modules_cannot_be_imported(module):
    _blocked(f"import {module}\nresult = '{module}'", match="ImportError|not supported")


@pytest.mark.parametrize("source", [
    "import os", "import os.path", "import os as o", "import json, os", "from os import getenv",
    "from os.path import join", "def f():\n    import os\nf()", "exec('import os')", "e = exec\ne('import os')",
    "x = eval('1')",
])
def test_os_cannot_be_imported(source):
    _blocked(source, match="not allowed")


def test_filesystem_is_not_reachable():
    for path in ("/etc/passwd", "/proc/self/environ", "/tmp/kairon_pwn_test"):
        _blocked(f"result = open({path!r}).read()", match="Permission denied")


def test_filesystem_write_is_not_reachable():
    _blocked(
        "f = open('/tmp/kairon_pwn_test', 'w')\nf.write('x')\nf.close()\nresult = 'wrote'",
        match="Permission denied",
    )


def test_no_import_hook_or_builtin_introspection():
    _blocked("result = __import__('os').system('id')", match="NameError")
    _blocked("result = ().__class__.__bases__[0].__subclasses__()", match="AttributeError")
    _blocked("result = globals()", match="NameError")


def test_class_has_no_dunder_mro_access():
    _blocked(
        "class A:\n    def __init__(self):\n        pass\nresult = A.__mro__",
        match="AttributeError",
    )


def test_direct_host_metadata_fetch_is_blocked():
    _blocked(
        "import _host\nresult = _host.http_request('GET', 'http://169.254.169.254/latest/meta-data/')",
        match="Cloud resource access is not allowed",
    )
    _blocked(
        "import _host\nresult = _host.http_request('GET', 'http://[::1]:22/')",
        match="Cloud resource access is not allowed",
    )


def test_cpu_busy_loop_is_killed_at_the_deadline():
    _blocked(
        "result = 0\nwhile True:\n    result += 1\n    if result > 10**8:\n        break",
        timeout=2,
        match="time limit",
    )


def test_memory_bomb_is_killed_at_the_deadline():
    _blocked(
        "l = []\nfor i in range(2 * 10**7):\n    l.append('x' * 100)\nresult = 'built'",
        timeout=3,
        match="time limit|memory limit",
    )


def test_oversize_result_value_is_rejected():
    _blocked("result = 'a' * 10**9", match="exceeds the maximum")


def test_helper_call_flood_hits_the_suspension_limit():
    def helper(x):
        return x

    with pytest.raises(AppException, match="suspension limit"):
        mb.run("for i in range(20000):\n    helper(i)\nresult = 'called'", {"helper": helper}, timeout=10)


def test_exotic_ip_encodings_of_metadata_are_still_blocked():
    # NAT64, 6to4 and IPv4-compatible encodings of 169.254.169.254: none are is_link_local or
    # is_private, so they only stay blocked because _ip_blocked defaults to deny. Pin that default.
    for host in ("64:ff9b::a9fe:a9fe", "::169.254.169.254", "2002:a9fe:a9fe::"):
        _blocked(
            f"import _host\nresult = _host.http_request('GET', 'http://[{host}]/')",
            match="Cloud resource access is not allowed",
        )

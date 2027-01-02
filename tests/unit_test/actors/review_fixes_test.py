import pickle
from urllib.parse import urlsplit

import mongomock
import pytest
from pymongo.errors import DuplicateKeyError

from kairon.events.job_owner import adopt_legacy_job, job_owned_by, record_job_owner
from kairon.shared.pyscript import polars_host
from kairon.shared.pyscript.script_http import _same_channel


def test_job_owner_cannot_be_taken_over():
    database = mongomock.MongoClient().db
    record_job_owner(database, "job", "victim")
    with pytest.raises(DuplicateKeyError):
        record_job_owner(database, "job", "attacker")
    assert job_owned_by(database, "job", "victim")


@pytest.mark.parametrize("prepared, allowed", [
    ("https://a.com/x", True), ("https://a.com:443/x", True), ("http://a.com/x", False), ("https://a.com:8443/x", False),
])
def test_action_url_keeps_scheme_and_port(prepared, allowed):
    assert _same_channel(urlsplit("https://a.com/x"), urlsplit(prepared)) is allowed


def test_polars_generators_are_bounded():
    with pytest.raises(ValueError):
        polars_host._int_range(10 ** 12)
    with pytest.raises(ValueError):
        polars_host._repeat(1, 10 ** 12)


def test_job_without_owner_is_adopted_only_by_its_bot():
    database = mongomock.MongoClient().db
    state = {"args": ("func", "scheduler_evaluator", {"predefined_objects": {"bot": "mine"}})}
    database.jobs.insert_one({"_id": "old", "job_state": pickle.dumps(state)})
    assert not adopt_legacy_job(database, "jobs", "old", "other")
    assert adopt_legacy_job(database, "jobs", "old", "mine")
    assert job_owned_by(database, "old", "mine")


def test_pinned_response_and_cookie_types_match():
    import httpx2
    jar = httpx2.Cookies()
    jar.update(httpx2.Response(200, headers={"set-cookie": "a=1"},
                               request=httpx2.Request("GET", "https://a.com")).cookies)
    assert jar.get("a") == "1"


def test_slot_cannot_rebind_helpers_to_another_bot():
    from unittest import mock

    from kairon.shared.concurrency.actors.pyscript_runner import HOST_HELPERS, PyScriptRunner
    from kairon.shared.pyscript.shared_pyscript_utils import PyscriptSharedUtility

    with mock.patch.object(PyscriptSharedUtility, "get_data", staticmethod(lambda collection, bot=None: bot)):
        out = PyScriptRunner().execute("seen = get_data('c')", {"bot": "A", "slot": {"bot": "B"}},
                                       host_helpers=HOST_HELPERS)
    assert out["seen"] == "A"


@pytest.mark.parametrize("cond", ["if resp:", "if(resp):", "if (resp):", "if not resp:", "if not (resp):",
                                  "if (not resp):", "while (resp):"])
def test_response_truthiness_rewrite_handles_parentheses(cond):
    from kairon.shared.pyscript.monty_backend import _rewrite

    assert "_t(resp)" in _rewrite(f"resp = requests.get('u')\n{cond}\n    pass\n")


def test_response_truthiness_rewrite_covers_alias_ternary_and_bool_ops():
    from kairon.shared.pyscript.monty_backend import _rewrite

    alias = _rewrite("resp = requests.get('u')\ns = resp\nif s:\n    pass\n")
    assert "if _t(s):" in alias
    ternary = _rewrite("resp = requests.get('u')\nx = 'yes' if resp else 'no'\n")
    assert "if _t(resp) else" in ternary
    assert "if resp else" not in ternary
    either = _rewrite("resp = requests.get('u')\nx = resp or 1\n")
    assert "(resp if _t(resp) else 1)" in either
    both = _rewrite("resp = requests.get('u')\nx = resp and flag\n")
    assert "(flag if _t(resp) else resp)" in both
    # a trailing response is the value of `or`, not a condition, so it stays the object
    assert _rewrite("resp = requests.get('u')\nx = 1 or resp\n").endswith("x = 1 or resp\n")


def test_response_truthiness_survives_reassignment_unicode_and_grouping():
    import ast

    from kairon.shared.pyscript.monty_backend import _rewrite

    reused = _rewrite("resp = requests.get('u')\nif resp:\n    pass\nresp = None\n")
    assert "if _t(resp):" in reused
    fallback = _rewrite("resp = requests.get('u')\nx = resp or 1\nresp = None\n")
    assert "(resp if _t(resp) else 1)" in fallback

    accent = _rewrite("resp = requests.get('u')\nok = 'é' if resp else 'no'\n")
    assert "if _t(resp) else" in accent
    ast.parse(accent)
    same_line = _rewrite("resp = requests.get('u')\nif 'café' and resp:\n    pass\n")
    assert "and _t(resp):" in same_line
    ast.parse(same_line)

    grouped = _rewrite("resp = requests.get('u')\nx = (not resp) and (a or b)\n")
    assert "((not _t(resp)) and (a or b))" in grouped
    ast.parse(grouped)


def test_script_response_body_is_capped(monkeypatch):
    import httpx2
    from kairon.exceptions import AppException
    from kairon.shared.pyscript import safe_httpx

    monkeypatch.setattr(safe_httpx, "MAX_RESPONSE_BYTES", 4)
    monkeypatch.setattr(safe_httpx, "reject_cloud_url", lambda url, **kw: "example.com")
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request",
                        lambda self, request: httpx2.Response(200, stream=httpx2.ByteStream(b"12345")))
    with pytest.raises(AppException, match="limited to 4 bytes"):
        safe_httpx.get("http://example.com/")


def test_legacy_event_job_owner_is_adopted():
    import pickle
    import mongomock
    from kairon.events.job_owner import adopt_legacy_job

    database = mongomock.MongoClient()["events"]
    database["jobs"].insert_one({"_id": "j1", "job_state": pickle.dumps({"args": ("model_training", {"bot": "a"})})})
    assert not adopt_legacy_job(database, "jobs", "j1", "b")
    assert adopt_legacy_job(database, "jobs", "j1", "a")

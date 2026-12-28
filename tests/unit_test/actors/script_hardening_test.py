from unittest import mock

import pytest

from kairon.exceptions import AppException
from kairon.shared.concurrency.actors.pyscript_runner import PyScriptRunner
from kairon.shared.pyscript.script_bind import pin_sender


class LibraryError(Exception):
    """Stands in for pymongo/httpx errors whose message can carry URLs or credentials."""


def _fn(sender_id, extra=None):
    return sender_id, extra


@pytest.fixture(autouse=True)
def fake_decrypt():
    # "enc:x" is the encrypted form of "x"; anything else is plain.
    def decrypt(value):
        if value.startswith("enc:"):
            return value[4:]
        raise ValueError("not encrypted")

    with mock.patch("kairon.Utility.decrypt_message", side_effect=decrypt):
        yield


def test_pin_sender_allows_same_plain_or_encrypted():
    pinned = pin_sender(_fn, "enc:x")
    assert pinned("enc:x")[0] == "enc:x"
    assert pinned("x")[0] == "x"
    assert pinned(sender_id="x", extra=1) == ("x", 1)


def test_pin_sender_rejects_other_sender():
    pinned = pin_sender(_fn, "enc:x")
    for call in (lambda: pinned("enc:y"), lambda: pinned(sender_id="y"), lambda: pinned(5)):
        with pytest.raises(AppException, match="conversation's sender"):
            call()


def test_pin_sender_fills_missing_and_passes_through_without_sender():
    assert pin_sender(_fn, "enc:x")(extra=2) == ("enc:x", 2)
    assert pin_sender(_fn, None) is _fn


def test_library_error_is_redacted():
    def helper():
        raise LibraryError("mongodb://user:secret@db:27017 refused")

    with pytest.raises(AppException) as exc:
        PyScriptRunner().execute("helper()", {"helper": helper})
    assert "secret" not in str(exc.value)
    assert "Helper failed (ref: " in str(exc.value)


def test_script_and_app_errors_keep_message():
    with pytest.raises(AppException, match="division by zero"):
        PyScriptRunner().execute("x = 1 / 0", {})

    def helper():
        raise AppException("Customer not found")

    with pytest.raises(AppException, match="Customer not found"):
        PyScriptRunner().execute("helper()", {"helper": helper})


def test_bind_locked_first_positional_does_not_shift_args():
    from kairon.shared.pyscript.script_bind import bind_script_args

    def f(bot, bsp_type, media_id):
        return bot, bsp_type, media_id

    bound = bind_script_args(f, bot="b")
    assert bound("b", "360dialog", "m") == ("b", "360dialog", "m")
    assert bound(bsp_type="x", media_id="m") == ("b", "x", "m")
    with pytest.raises(AppException, match="cannot be overridden"):
        bound("other", "360dialog", "m")
    with pytest.raises(AppException, match="cannot be overridden"):
        bound("360dialog", "m", bot="other")


def test_memory_bomb_is_contained_and_worker_survives():
    with pytest.raises(AppException):
        PyScriptRunner().execute("x = 'a' * (8 * 1024 ** 3)", {}, timeout=20)
    assert PyScriptRunner().execute("y = 1 + 1", {}, timeout=20)["y"] == 2


def test_missing_timeout_gets_default_deadline():
    with mock.patch("kairon.shared.concurrency.actors.pyscript_runner.DEFAULT_SCRIPT_TIMEOUT", 1):
        with pytest.raises(Exception, match="(?i)timed out|timeout"):
            PyScriptRunner().execute("while True:\n    pass", {})


def test_reject_dollar_keys_at_any_depth():
    from kairon.shared.pyscript.script_bind import reject_dollar_keys
    reject_dollar_keys({"a": [{"b": 1}]})
    for bad in ({"$set": 1}, {"a": {"$where": "1"}}, {"a": [{"$regex": "x"}]}):
        with pytest.raises(AppException):
            reject_dollar_keys(bad)


def test_reject_line_breaks_includes_unicode_separators():
    from kairon.shared.pyscript.script_bind import reject_line_breaks
    reject_line_breaks("a@b.com", "to_email")
    for bad in ("a\nb", "a\rb", "a\u2028b", "a\u2029b", "a\x85b", None):
        with pytest.raises(AppException):
            reject_line_breaks(bad, "to_email")


def test_strip_endpoint_keys_nested_case_insensitive():
    from kairon.shared.pyscript.script_bind import strip_endpoint_keys
    body = {"api_base": "x", "Base_URL": "y", "ok": 1, "n": [{"API_BASE": "z", "k": 2}]}
    assert strip_endpoint_keys(body) == {"ok": 1, "n": [{"k": 2}]}


def test_limit_calls_caps_per_execution():
    from kairon.shared.pyscript.script_bind import limit_calls
    send = limit_calls(lambda: "sent", 2, "emails")
    assert send() == send() == "sent"
    with pytest.raises(AppException, match="At most 2 emails"):
        send()


def test_pin_order_owner_checks_order_sender():
    from kairon.shared.pyscript.script_bind import pin_order_owner
    from bson import ObjectId
    oid = str(ObjectId())
    fn = lambda order_id: order_id
    assert pin_order_owner(fn, None, "b") is fn
    pinned = pin_order_owner(fn, "enc:x", "b")
    with mock.patch("kairon.shared.data.data_objects.OrderDetails") as od:
        od.objects.return_value.only.return_value.first.return_value = mock.Mock(sender_id="x")
        assert pinned(oid) == oid
        od.objects.return_value.only.return_value.first.return_value = mock.Mock(sender_id="y")
        with pytest.raises(AppException, match="Order not found"):
            pinned(oid)
        with pytest.raises(AppException, match="Order not found"):
            pinned("not-an-id")


def test_add_schedule_job_rejects_kwargs():
    from kairon.shared.pyscript.callback_pyscript_utils import CallbackScriptUtility
    with pytest.raises(AppException, match="kwargs"):
        CallbackScriptUtility.add_schedule_job("a", None, {}, "UTC", bot="b", kwargs={"x": 1})


def test_send_email_rejects_injection_and_multiple_recipients():
    from kairon.shared.pyscript.callback_pyscript_utils import CallbackScriptUtility
    for to, subj in (("a@b.com,c@d.com", "s"), ("a@b.com", "s\nBcc: x@y.com"), ("a@b.com;c@d.com", "s")):
        with pytest.raises(AppException):
            CallbackScriptUtility.send_email("act", "f@b.com", to, subj, "body", "bot")


def test_add_data_analytics_validation():
    from kairon.shared.pyscript.callback_pyscript_utils import CallbackScriptUtility
    add = CallbackScriptUtility.add_data_analytics
    for payload in ([{"collection_name": "c", "data": {"$x": 1}}], ["str"], [{"data": {}}],
                    [{"collection_name": "c"}] * 501, [{"collection_name": "c", "data": "x" * 300000}]):
        with pytest.raises(AppException):
            add("u", payload, bot="b")


def test_reject_unsafe_collection_name():
    from kairon.shared.pyscript.script_bind import reject_unsafe_collection_name
    reject_unsafe_collection_name("orders_2024")
    for bad in ("a/../victim_x", "a b", "", "x" * 65, "a%2f", None, "a.b"):
        with pytest.raises(AppException, match="Collection name"):
            reject_unsafe_collection_name(bad)


def test_create_vector_collection_rejects_traversal():
    from kairon.shared.pyscript.callback_pyscript_utils import CallbackScriptUtility
    with pytest.raises(AppException, match="Collection name"):
        CallbackScriptUtility.create_vector_collection("a/../victim", "m", "u", bot="b")


def test_evaluate_route_requires_script_auth(monkeypatch):
    from fastapi import FastAPI
    from starlette.testclient import TestClient
    from kairon import Utility
    from kairon.evaluator.router import pyscript as route
    from kairon.shared.pyscript.script_auth import SCRIPT_HELPER_HEADER, script_helper_token

    monkeypatch.setitem(Utility.environment["security"], "secret_key", "test-secret")
    app = FastAPI()
    app.include_router(route.router)
    client = TestClient(app)
    body = {"source_code": "x = 1"}
    assert client.post("/evaluate", json=body).status_code == 401
    assert client.post("/evaluate", json=body, headers={SCRIPT_HELPER_HEADER: "wrong"}).status_code == 401
    with mock.patch.object(route.EvaluatorProcessor, "evaluate_pyscript", return_value={"x": 1}):
        ok = client.post("/evaluate", json=body, headers={SCRIPT_HELPER_HEADER: script_helper_token("test-secret")})
    assert ok.status_code == 200


def test_analytics_timeout_kills_process_group():
    import subprocess
    from kairon.shared.concurrency.actors import analytics_runner as ar

    proc = mock.Mock(pid=4242)
    proc.communicate.side_effect = [subprocess.TimeoutExpired("w", 1), ("", "")]
    with mock.patch("subprocess.Popen", return_value=proc), \
            mock.patch("os.killpg") as killpg, \
            mock.patch.object(ar, "ANALYTICS_TIMEOUT", 1):
        with pytest.raises(AppException, match="timed out"):
            ar.AnalyticsRunner().execute("x = 1", {"bot": "b"})
    killpg.assert_called_once()
    assert killpg.call_args.args[0] == 4242


def test_reject_unsafe_model_id_and_oversize_source(monkeypatch):
    from kairon.shared.pyscript import script_bind as sb
    sb.reject_unsafe_model_id("openai/gpt-4o-mini")
    for bad in ("a b", "x;y", "", None, "a" * 101):
        with pytest.raises(AppException):
            sb.reject_unsafe_model_id(bad)
    monkeypatch.setenv("SCRIPT_ALLOWED_MODELS", "ok/model")
    with pytest.raises(AppException):
        sb.reject_unsafe_model_id("other/model")
    sb.reject_unsafe_model_id("ok/model")
    with pytest.raises(AppException):
        sb.reject_oversize_source("x" * (sb.MAX_SOURCE_BYTES + 1))
    sb.reject_oversize_source("x = 1")


def test_reject_unsafe_input_source(monkeypatch):
    import socket
    from kairon.shared.pyscript import script_bind as sb

    def resolve(ip):
        monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", (ip, 443))])

    resolve("93.184.216.34")
    sb.reject_unsafe_input_source("https://example.com/a.pdf")
    for bad in ("file:///etc/passwd", "ftp://example.com/x", "example.com", None):
        with pytest.raises(AppException):
            sb.reject_unsafe_input_source(bad)
    for ip in ("127.0.0.1", "10.0.0.5", "169.254.169.254"):
        resolve(ip)
        with pytest.raises(AppException):
            sb.reject_unsafe_input_source("http://internal.example/x")


def test_prod_script_compat_imports_hosts_and_filters():
    from kairon.shared.pyscript import script_http as sh
    from kairon.shared.pyscript.script_bind import reject_script_filter
    imp = sh._wrap_import(None)
    assert imp("requests") is sh.script_requests
    for name in ("math", "random", "string"):
        assert imp(name).__name__ == name
    for name in ("os", "loguru", "boto3"):
        with pytest.raises(Exception):
            imp(name)
    assert not sh._named_cloud("maps.googleapis.com")
    assert sh._named_cloud("storage.googleapis.com")
    assert sh._named_cloud("x.s3.us-east-1.amazonaws.com")
    reject_script_filter({"$and": [{"data.id": {"$in": [1]}}, {"d": {"$regex": "x", "$gte": 1}}]}, ("bot",))
    for bad in ({"$where": "1"}, {"a": {"$expr": 1}}, {"a": {"$function": 1}}):
        with pytest.raises(AppException):
            reject_script_filter(bad, ("bot",))


def test_script_requests_goes_through_guard():
    from kairon.shared.pyscript import script_http as sh
    with pytest.raises(AppException):
        sh.script_requests.get("http://169.254.169.254/latest/meta-data")
    with pytest.raises(AppException):
        sh.script_requests.post("https://agtechteststorage.blob.core.windows.net/x", json={})


def test_analytics_worker_is_credential_free(monkeypatch):
    from kairon.shared.concurrency.actors import analytics_runner as ar
    from kairon.shared.pyscript import analytics_worker

    monkeypatch.setenv("DATABASE_URL", "mongodb://user:pw@db/x")
    monkeypatch.setenv("SECRET_KEY", "s3cret")
    monkeypatch.setenv("PATH", "/usr/bin")
    env = ar._child_env()
    assert env.get("PATH") == "/usr/bin"
    assert "DATABASE_URL" not in env and "SECRET_KEY" not in env
    assert not hasattr(analytics_worker, "connect") and not hasattr(analytics_worker, "Utility")


def test_analytics_runner_helpers_run_in_runner_over_rpc():
    """Real worker subprocess: helpers run here with bindings; typed values survive the socket."""
    from datetime import datetime
    from bson import ObjectId
    from kairon.shared.concurrency.actors.analytics_runner import AnalyticsRunner
    from kairon.shared.pyscript.shared_pyscript_utils import PyscriptSharedUtility

    seen = {}

    def fake_get_data(collection_name, user, data_filter, kwargs=None, bot=None):
        seen["bot"] = bot
        return {"data": [{"when": datetime(2024, 5, 6, 7, 8), "oid": ObjectId("65f0000000000000000000aa")}]}

    with mock.patch.object(PyscriptSharedUtility, "get_data", staticmethod(fake_get_data)):
        out = AnalyticsRunner().execute(
            "row = get_data('c', 'u', {})['data'][0]\nyear = row['when'].year\noid_text = str(row['oid'])",
            {"slot": {"bot": "real-bot"}})
    assert out["success"] is True
    assert out["data"]["year"] == 2024
    assert out["data"]["oid_text"] == "65f0000000000000000000aa"
    assert seen["bot"] == "real-bot"

    with pytest.raises(AppException, match="cannot be overridden"):
        AnalyticsRunner().execute("get_data('c', 'u', {}, bot='other')", {"slot": {"bot": "real-bot"}})


def test_script_regex_and_query_limits():
    from kairon.shared.pyscript.script_bind import reject_script_filter
    reject_script_filter({"name": {"$regex": "^ab.*c$"}}, ())
    for bad in ("(a+)+$", "(.*)*x", "x" * 201, 5):
        with pytest.raises(AppException):
            reject_script_filter({"name": {"$regex": bad}}, ())

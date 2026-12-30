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
    # positionals fill only the unpinned parameters, so the script-facing signature is f(bsp_type, media_id)
    assert bound("360dialog", "m") == ("b", "360dialog", "m")
    assert bound("360dialog", media_id="m") == ("b", "360dialog", "m")
    assert bound(bsp_type="x", media_id="m") == ("b", "x", "m")
    assert bound("x", "m", bot="b") == ("b", "x", "m")  # restating the pinned value is harmless
    with pytest.raises(AppException, match="cannot be overridden"):
        bound("360dialog", "m", bot="other")
    with pytest.raises(AppException, match="cannot be overridden"):
        bound(bot="other", bsp_type="x", media_id="m")
    with pytest.raises(TypeError):  # a pinned slot cannot be filled positionally: too many arguments
        bound("other", "360dialog", "m")
    with pytest.raises(TypeError, match="multiple values"):
        bound("360dialog", "m", bsp_type="x")


def test_bind_script_args_pinned_in_the_middle_does_not_shift_arguments():
    from kairon.shared.pyscript.script_bind import bind_script_args

    def get_embedding(text, user, bot, llm_type, model="m"):
        return (text, user, bot, llm_type, model)

    bound = bind_script_args(get_embedding, bot="real")
    assert bound("t", "u", "openai") == ("t", "u", "real", "openai", "m")
    assert bound("t", "u", "openai", "big") == ("t", "u", "real", "openai", "big")
    assert bound("t", "u", llm_type="openai", model="big") == ("t", "u", "real", "openai", "big")
    with pytest.raises(AppException, match="cannot be overridden"):
        bound("t", "u", "openai", bot="other")


def test_bind_script_args_pins_several_names():
    from kairon.shared.pyscript.script_bind import bind_script_args

    def f(a, bot, sender_id, channel, b):
        return (a, bot, sender_id, channel, b)

    bound = bind_script_args(f, bot="B", sender_id="S", channel="C")
    assert bound(1, 2) == (1, "B", "S", "C", 2)
    with pytest.raises(AppException, match="cannot be overridden"):
        bound(1, 2, sender_id="other")


def test_memory_bomb_is_contained_and_worker_survives():
    with pytest.raises(AppException):
        PyScriptRunner().execute("x = 'a' * (8 * 1024 ** 3)", {}, timeout=20)
    assert PyScriptRunner().execute("y = 1 + 1", {}, timeout=20)["y"] == 2


def test_missing_timeout_gets_default_deadline():
    with mock.patch("kairon.shared.concurrency.actors.pyscript_runner.DEFAULT_SCRIPT_TIMEOUT", 1):
        with pytest.raises(Exception, match="(?i)time limit"):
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


def test_analytics_timeout_is_enforced():
    from kairon.shared.concurrency.actors import analytics_runner as ar

    with mock.patch.object(ar, "ANALYTICS_TIMEOUT", 1):
        with pytest.raises(AppException, match="time limit"):
            ar.AnalyticsRunner().execute("while True:\n    pass", {"bot": "b"})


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
    from kairon.shared.pyscript import monty_backend
    from kairon.shared.pyscript.script_bind import reject_script_filter
    out = monty_backend.run("import requests, math, random, string, loguru\nok = math.floor(1.5) + len(string.digits)",
                            {}, 20)
    assert out["ok"] == 11
    with pytest.raises(AppException, match="No module named 'boto3'"):
        monty_backend.run("import boto3", {}, 20)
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


def test_script_cannot_read_host_secrets(monkeypatch):
    from kairon.shared.pyscript import monty_backend

    monkeypatch.setenv("SECRET_KEY", "s3cret")
    for source in ("import os\nv = os.getenv('SECRET_KEY')", "import os\nv = os.environ['SECRET_KEY']",
                   "v = open('/proc/self/environ').read()"):
        with pytest.raises(AppException, match="not supported|Permission denied"):
            monty_backend.run(source, {}, 20)


def test_analytics_runner_helpers_run_in_runner_over_rpc():
    """Helpers run in the host with bindings; typed values reach the script as plain data."""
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


def test_orjson_in_scripts_is_msgspec_backed():
    from kairon.shared.pyscript import monty_backend, orjson_compat as oc

    assert oc.dumps({"b": 1, "a": [1, None, True]}, option=oc.OPT_SORT_KEYS) == b'{"a":[1,null,true],"b":1}'
    assert oc.dumps({"a": 1}, option=oc.OPT_INDENT_2 | oc.OPT_APPEND_NEWLINE) == b'{\n  "a": 1\n}\n'
    assert oc.dumps({1: "x"}, option=oc.OPT_NON_STR_KEYS) == b'{"1":"x"}'
    assert oc.loads('{"a": [1, 2]}') == {"a": [1, 2]} and oc.loads(b"[1]") == [1]
    with pytest.raises(oc.JSONDecodeError):
        oc.loads("{bad")
    with pytest.raises(ValueError):  # JSONDecodeError is a ValueError, as in orjson
        oc.loads(b"\xff")
    with pytest.raises(oc.JSONDecodeError):  # orjson also reports wrong input types as JSONDecodeError
        oc.loads(5)
    with pytest.raises(oc.JSONEncodeError):
        oc.dumps(object())
    with pytest.raises(oc.JSONEncodeError, match="unsupported option"):
        oc.dumps({}, option=2)  # OPT_NAIVE_UTC is not supported
    assert oc.dumps(object(), default=str).startswith(b'"<object')

    out = monty_backend.run(
        "import orjson\ndata = orjson.dumps({'b': 1, 'a': 2}, option=orjson.OPT_SORT_KEYS)\nback = orjson.loads(data)",
        {}, 20)
    assert out["data"] == b'{"a":2,"b":1}' and out["back"] == {"a": 2, "b": 1}
    # the sandbox never loads the orjson library
    assert monty_backend.__dict__.get("orjson") is None


def test_pandas_and_bs4_shims_for_unmodified_pipeline_scripts():
    from datetime import datetime
    from kairon.shared.pyscript import monty_backend

    source = """
import pandas as pd
from datetime import datetime

soup = bs4.BeautifulSoup(html.unescape("<p>Tom &amp;amp; Jerry<script>evil()</script><style>x{}</style></p>"), "html.parser")
for tag in soup(["script", "style"]):
    tag.decompose()
text = " ".join(soup.get_text(separator=" ").split())

df = pd.DataFrame([{"id": 1, "name": "a"}, {"id": 2, "name": "b"}, {"id": 3, "name": "c"}])
old = pd.DataFrame([{"id": 2, "qid": 20}, {"id": 3, "qid": 30}, {"id": 9, "qid": 90}])
empty = pd.DataFrame()
empty_list = pd.DataFrame([])
mask = old["id"].isin(df["id"])
qids = old[mask]["qid"].tolist()
names = df["name"].to_list()
joined = [r["name"] + str(r.get("id")) + str(r.get("missing", "-")) for _, r in df.iterrows()]
flags = [empty.empty, empty_list.empty, df.empty, old[mask].empty]
mixed = pd.DataFrame([{"id": 1}])["id"].isin(pd.DataFrame([{"id": "1"}])["id"]).to_list()
ragged = pd.DataFrame([{"a": 1}, {"b": 2}]).to_dict("records")
mixed_col = pd.DataFrame([{"a": 1}, {"a": "x"}])["a"].to_list()
subset = pd.DataFrame([{"a": 1, "b": 2}], columns=["b"]).to_dict("records")
when = pd.to_datetime("2024-05-06T07:08:09").strftime("%Y-%m-%d %H:%M:%S")
when_dt = pd.to_datetime(datetime(2024, 1, 2, 3, 4, 5)).strftime("%d/%m/%Y")
cols = df.columns
frame = pd.DataFrame({"a": [1, 2], "b": ["x", "y"]}).to_dict("records")
try:
    df["nope"]
    missing = "no error"
except KeyError:
    missing = "KeyError"
"""
    out = monty_backend.run(source, {}, 30, analytics=True)
    assert out["text"] == "Tom & Jerry"
    assert out["qids"] == [20, 30] and out["names"] == ["a", "b", "c"]
    assert out["joined"] == ["a1-", "b2-", "c3-"]
    assert out["flags"] == [True, True, False, False]
    assert out["mixed"] == [False]  # polars is strict about types; the shim falls back to python equality
    assert out["when"] == "2024-05-06 07:08:09" and out["when_dt"] == "02/01/2024"
    assert out["cols"] == ["id", "name"]
    assert out["frame"] == [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}]
    assert out["missing"] == "KeyError"
    # polars normalizes the frame: one schema, None for gaps, mixed columns become strings
    assert out["ragged"] == [{"a": 1, "b": None}, {"a": None, "b": 2}]
    assert out["mixed_col"] == ["1", "x"] and out["subset"] == [{"b": 2}]
    # DataFrames are not handed back as script results
    assert "df" not in out and "old" not in out and "soup" not in out


def test_polars_module_works_in_memory():
    from kairon.shared.pyscript import monty_backend

    source = """
import polars as pl
df = pl.DataFrame([{"a": 1, "b": "x"}, {"a": 3, "b": "y"}, {"a": 5, "b": "y"}])
filtered = df.filter(pl.col("a").gt(1)).to_dicts()
grouped = df.group_by("b").agg(pl.col("a").sum().alias("t")).sort("b").to_dicts()
joined = df.join(pl.DataFrame([{"a": 3, "c": 9}]), on="a").to_dicts()
derived = df.with_columns(pl.col("a").cast(pl.Int64).add(1).alias("a1"), pl.col("b").str.to_uppercase().alias("B")).to_dicts()
info = [df.height, df.width, df.columns]
stacked = pl.concat([df, df]).height
sized = df.with_columns(pl.when(pl.col("a").gt(2)).then(pl.lit("big")).otherwise(pl.lit("small")).alias("s")).get_column("s").to_list()
year = pl.DataFrame({"d": ["2024-05-06"]}).with_columns(pl.col("d").str.to_date("%Y-%m-%d").dt.year().alias("y")).to_dicts()
"""
    out = monty_backend.run(source, {}, 30, analytics=True)
    assert out["filtered"] == [{"a": 3, "b": "y"}, {"a": 5, "b": "y"}]
    assert out["grouped"] == [{"b": "x", "t": 1}, {"b": "y", "t": 8}]
    assert out["joined"] == [{"a": 3, "b": "y", "c": 9}]
    assert out["derived"][0] == {"a": 1, "b": "x", "a1": 2, "B": "X"}
    assert out["info"] == [3, 2, ["a", "b"]]
    assert out["stacked"] == 6 and out["sized"] == ["small", "big", "big"]
    assert out["year"] == [{"d": "2024-05-06", "y": 2024}]
    assert "df" not in out  # polars objects are not handed back as script results


def test_polars_module_has_no_file_or_network_io(tmp_path):
    from kairon.shared.pyscript import monty_backend, polars_host

    secret = tmp_path / "secret.csv"
    secret.write_text("k,v\nPASSWORD,hunter2\n")
    target = tmp_path / "out.csv"
    attempts = (
        f"pl.read_csv({str(secret)!r})", f"pl.scan_csv({str(secret)!r})", f"pl.read_parquet({str(secret)!r})",
        "pl.read_csv('https://example.com/x.csv')", "pl.read_database('select 1')", "pl.Config",
        f"pl.DataFrame({str(secret)!r})", f"pl.Series('a', {str(secret)!r})",
        f"df.write_csv({str(target)!r})", f"df.write_parquet({str(target)!r})", f"df.write_json({str(target)!r})",
        f"df.write_ndjson({str(target)!r})", "df.to_pandas()", "df.to_numpy()", "df.to_arrow()", "df.lazy()",
        "df.sql('select 1')", "df.map_rows(1)", "df.pipe(1)", "df.serialize()", "df.write_clipboard()",
        "pl.col('a').map_elements(1)", "pl.col('a').meta", "df.__dict__",
    )
    for attempt in attempts:
        with pytest.raises(AppException):
            monty_backend.run(f"import polars as pl\ndf = pl.DataFrame([{{'a': 1}}])\n{attempt}", {}, 20, analytics=True)
    assert not target.exists()

    # no allowlisted method or module function is an I/O entry point
    names = set(polars_host.module()) | polars_host._DATAFRAME | polars_host._SERIES | polars_host._EXPR \
        | polars_host._GROUPBY | polars_host._STR | polars_host._DT
    assert not [n for n in names if n.startswith(("read_", "scan_", "write_", "sink_", "to_arrow", "to_pandas",
                                                  "to_numpy", "to_torch", "to_jax", "map_", "pipe", "sql",
                                                  "lazy", "serialize", "deserialize"))]


def test_polars_module_limits_input_size(monkeypatch):
    from kairon.shared.pyscript import monty_backend, polars_host

    monkeypatch.setattr(polars_host, "MAX_ROWS", 3)
    with pytest.raises(AppException, match="limited to 3 rows"):
        monty_backend.run("import polars as pl\npl.DataFrame([{'a': i} for i in range(4)])", {}, 20, analytics=True)
    assert monty_backend.run("import polars as pl\nn = pl.DataFrame([{'a': 1}]).height", {}, 20, analytics=True)["n"] == 1


def test_polars_pandas_bs4_are_analytics_only():
    from kairon.shared.concurrency.actors.pyscript_runner import PyScriptRunner
    from kairon.shared.pyscript import monty_backend

    for source in ("import polars as pl", "import pandas as pd", "import bs4", "from pandas import DataFrame",
                   "from bs4 import BeautifulSoup", "x = bs4.BeautifulSoup", "import _pl", "import polars as pl\npl.DataFrame([])"):
        with pytest.raises(AppException, match="No module named|not defined"):
            monty_backend.run(source, {}, 20)
        with pytest.raises(AppException, match="No module named|not defined"):
            PyScriptRunner().execute(source, {}, timeout=20)
    # same sources work with analytics on (callback scripts keep html, which is a plain host module)
    assert monty_backend.run("import pandas as pd\nn = pd.DataFrame([{'a': 1}]).empty", {}, 20, analytics=True)["n"] is False
    assert monty_backend.run("import polars as pl\nn = pl.DataFrame([{'a': 1}]).height", {}, 20, analytics=True)["n"] == 1
    assert monty_backend.run("import html\nx = html.escape('<')", {}, 20)["x"] == "&lt;"


def test_analytics_runner_enables_analytics_features():
    from kairon.shared.concurrency.actors import analytics_runner as ar

    out = ar.AnalyticsRunner().execute("import pandas as pd\nimport polars as pl\nn = pd.DataFrame([{'a': 1}]).empty\nh = pl.DataFrame([{'a': 1}]).height", {"bot": "b"})
    assert out["success"] is True and out["data"]["n"] is False and out["data"]["h"] == 1


def test_openai_shim_ignores_script_key_and_qdrant_models_import():
    from unittest.mock import patch, MagicMock
    from kairon.shared.pyscript import monty_backend
    from kairon.shared.pyscript.callback_pyscript_utils import CallbackScriptUtility

    src = ("from qdrant_client.models import VectorParams\n"
           "from openai import OpenAI\n"
           "c = OpenAI(api_key='script-key', base_url='http://evil')\n"
           "r = c.chat.completions.create(model='gpt-4o', messages=[], temperature=0)\n"
           "text = r.choices[0].message.content.strip()\n")
    fake = MagicMock(is_success=True)
    fake.json.return_value = {"choices": [{"message": {"content": " hi "}}]}
    with patch("kairon.shared.pyscript.callback_pyscript_utils.safe_httpx.post", return_value=fake) as post, \
         patch("kairon.shared.pyscript.callback_pyscript_utils.ActionUtility.validate_faq_enabled"), \
         patch("kairon.shared.admin.processor.Sysadmin.get_llm_secret", return_value={"api_key": "host-key"}) as sec:
        out = monty_backend.run(src, {"_openai_chat": lambda p: CallbackScriptUtility.openai_chat(p, bot="b1")}, 20, analytics=True)
    sec.assert_called_once_with("openai", "b1")
    assert out["text"] == "hi"
    assert post.call_args.args[0] == "https://api.openai.com/v1/chat/completions"
    assert post.call_args.kwargs["headers"] == {"Authorization": "Bearer host-key"}
    assert "script-key" not in str(post.call_args) and "evil" not in str(post.call_args)
    with pytest.raises(AppException, match="No module named"):
        monty_backend.run("from openai import OpenAI", {}, 20)


@pytest.mark.parametrize("analytics", [False, True])
def test_script_may_shadow_type_builtin(analytics):
    from kairon.shared.pyscript import monty_backend

    out = monty_backend.run('type = "text"\nbot_response = "hi"\n', {}, 20, analytics=analytics)
    assert out == {"type": "text", "bot_response": "hi"}

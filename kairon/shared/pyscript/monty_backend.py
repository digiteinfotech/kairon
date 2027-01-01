"""Run tenant scripts in pydantic-monty: a Rust Python-subset interpreter in its own worker process.

The interpreter has no file, network or environment access. Everything a script can do is a host function passed in
as a helper. Script-visible differences from CPython:
- `httpx` and `requests` are sandbox-side shims over the host `http_request` (SSRF guard, no redirects to cloud hosts);
  responses are plain data wrapped in a small class. `timeout`, `verify` and `follow_redirects` are ignored.
- `orjson` (a msgspec-backed stand-in, not the orjson library), `html` and `string` are host modules (analytics runs also get `polars`, `pandas` and `bs4`, see `run(analytics=True)`); `json`, `re`, `datetime`, `decimal`, `time`, `math` are Monty's own.
- `.utcnow()` is rewritten to `.now(utc).replace(tzinfo=None)` on the same line (Monty has no `utcnow`).
- No `bs4`, `urllib`, `uuid` or `hmac`. Helpers that need them run on the host.
- Helpers see only plain values: dict keys become str, tuple/set become list, unknown types become str.
"""
import ast
import bisect
import datetime as _dt
import decimal as _dec
import html as _html
import io
import json as _json
import os
import re
import signal
import string as _string
import threading
import time
import tokenize
import unicodedata
import uuid
from types import ModuleType

import pydantic_monty as monty
from loguru import logger

from kairon.exceptions import AppException
from kairon.shared.pyscript import orjson_compat, pandas_shim, polars_host

_AUTHOR_ERRORS = (AppException, SyntaxError, NameError, KeyError, TypeError, ValueError, AttributeError,
                  IndexError, ZeroDivisionError, ImportError)
_BUILTIN_ERRORS = {c.__name__: c for c in _AUTHOR_ERRORS if c is not AppException}
_HTTP_OPTS = ("headers", "params", "json", "data", "content")
_HTTP_CALL_TIMEOUT = 30
_SCRIPT_FEED = "<python-input-1>"  # the script is the second feed in its session (the prelude is the first)

_SHIMS = '''
import _host

class _Ns:
    def __init__(self, items):
        for k in items:
            setattr(self, k, items[k])

class _Response:
    def __init__(self, raw):
        self.status_code = raw["status_code"]
        self.headers = raw["headers"]
        self.text = raw["text"]
        self.content = raw["content"]
        self.ok = raw["status_code"] < 400
        self.is_success = 200 <= raw["status_code"] < 300
        self._json = raw["json"]

    def json(self):
        if self._json is None and self.text.strip() != "null":
            raise ValueError("Response body is not valid JSON")
        return self._json

    def raise_for_status(self):
        if not self.ok:
            raise Exception("HTTP error " + str(self.status_code))
        return self

def _rq_request(method, url, **kwargs):
    opts = {}
    for key in kwargs:
        if key in ("timeout", "verify", "allow_redirects", "follow_redirects"):
            continue
        value = kwargs[key]
        if key == "data" and isinstance(value, (str, bytes)):
            opts["content"] = value
        elif key in ("headers", "params", "json", "data", "content"):
            opts[key] = value
        else:
            raise Exception("http option '" + key + "' is not supported in callback scripts")
    return _Response(_host.http_request(method, url, **opts))

def _rq_get(url, **kwargs):
    return _rq_request("GET", url, **kwargs)

def _rq_post(url, **kwargs):
    return _rq_request("POST", url, **kwargs)

def _rq_put(url, **kwargs):
    return _rq_request("PUT", url, **kwargs)

def _rq_patch(url, **kwargs):
    return _rq_request("PATCH", url, **kwargs)

def _rq_delete(url, **kwargs):
    return _rq_request("DELETE", url, **kwargs)

def _rq_head(url, **kwargs):
    return _rq_request("HEAD", url, **kwargs)

def _rq_options(url, **kwargs):
    return _rq_request("OPTIONS", url, **kwargs)

class _Client:
    def __init__(self, **kwargs):
        for key in kwargs:
            if key not in ("headers", "params", "base_url"):
                raise Exception("httpx.Client option '" + key + "' is not supported in callback scripts")
        self._headers = kwargs.get("headers") or {}
        self._params = kwargs.get("params") or {}
        self._base_url = kwargs.get("base_url") or ""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def _merge(self, url, kwargs):
        if self._base_url and "://" not in url:
            url = self._base_url.rstrip("/") + "/" + url.lstrip("/")
        if self._headers:
            merged = dict(self._headers)
            merged.update(kwargs.get("headers") or {})
            kwargs["headers"] = merged
        if self._params:
            merged = dict(self._params)
            merged.update(kwargs.get("params") or {})
            kwargs["params"] = merged
        return url, kwargs

    def request(self, method, url, **kwargs):
        url, kwargs = self._merge(url, kwargs)
        return _rq_request(method, url, **kwargs)

    def get(self, url, **kwargs):
        url, kwargs = self._merge(url, kwargs)
        return _rq_request("GET", url, **kwargs)

    def post(self, url, **kwargs):
        url, kwargs = self._merge(url, kwargs)
        return _rq_request("POST", url, **kwargs)

    def put(self, url, **kwargs):
        url, kwargs = self._merge(url, kwargs)
        return _rq_request("PUT", url, **kwargs)

    def patch(self, url, **kwargs):
        url, kwargs = self._merge(url, kwargs)
        return _rq_request("PATCH", url, **kwargs)

    def delete(self, url, **kwargs):
        url, kwargs = self._merge(url, kwargs)
        return _rq_request("DELETE", url, **kwargs)

    def head(self, url, **kwargs):
        url, kwargs = self._merge(url, kwargs)
        return _rq_request("HEAD", url, **kwargs)

    def options(self, url, **kwargs):
        url, kwargs = self._merge(url, kwargs)
        return _rq_request("OPTIONS", url, **kwargs)

def _t(r):
    return r.ok if isinstance(r, _Response) else bool(r)

class _Log:
    def _drop(self, *args, **kwargs):
        return None

    def trace(self, *a, **k): return None
    def debug(self, *a, **k): return None
    def info(self, *a, **k): return None
    def success(self, *a, **k): return None
    def warning(self, *a, **k): return None
    def error(self, *a, **k): return None
    def critical(self, *a, **k): return None
    def exception(self, *a, **k): return None
    def log(self, *a, **k): return None

_lg = _Ns({"logger": _Log()})
_rq = _Ns({"request": _rq_request, "get": _rq_get, "post": _rq_post, "put": _rq_put, "patch": _rq_patch,
           "delete": _rq_delete, "head": _rq_head, "options": _rq_options, "Response": _Response,
           "Client": _Client})
httpx = _rq
requests = _rq
'''
# __kt_keep is defined before the script so `type = "text"` in a script cannot shadow the `type` it needs.
_KEEP = ("def __kt_keep(v, __type=type):\n    n = __type(v).__name__\n"
         "    return n not in ('function', 'module', 'type', 'builtin_function_or_method', 'method') and not n.startswith('_') "
         "and not n.endswith(('DataFrame', 'Series', 'Expr', 'GroupBy', 'When', 'Then', 'NameSpace'))\n")
_PRELUDE = "import json\nfrom datetime import timezone as _tz\n_tz_utc = _tz.utc\n" + _KEEP + _SHIMS
# Analytics pipelines only: `pandas` (polars-backed), `bs4`, `polars`, and `html`/`bs4` as globals. Callback and
# execute-python scripts do not get them.
_VENDOR = '''
class _Obj:
    def __init__(self, data):
        self._d = data
        for k in data:
            v = data[k]
            if isinstance(v, dict):
                v = _Obj(v)
            elif isinstance(v, list):
                v = [_Obj(i) if isinstance(i, dict) else i for i in v]
            setattr(self, k, v)

    def model_dump(self):
        return self._d

class _OpenAI:
    # api_key / base_url from the script are ignored: the host holds the key and the endpoint.
    def __init__(self, api_key=None, base_url=None, **kwargs):
        self.chat = _Ns({"completions": _Ns({"create": self._chat})})

    def _chat(self, **kwargs):
        return _Obj(_openai_chat(kwargs))

_openai = _Ns({"OpenAI": _OpenAI})

def _VectorParams(**kwargs):
    return kwargs

_qdrant_models = _Ns({"VectorParams": _VectorParams})
'''
_ANALYTICS_PRELUDE = pandas_shim.SOURCE + _VENDOR

_UTCNOW = re.compile(r"\.utcnow\(\)")
_IMPORT_LINE = re.compile(r"^([ \t]*)import ([\w., \t]+?)([ \t]*(?:#.*)?)$", re.M)
# A single-line parenthesized list (`from requests import (get, post)`) is matched; a list split across
# several lines is not, since every rewrite here is same-line only so that error line numbers still hold.
_FROM_SHIM = re.compile(r"^([ \t]*)from ([\w.]+) import (\([\w, \t]+\)|[\w, \t]+?)([ \t]*(?:#.*)?)$", re.M)
_SHIM_OBJ = {"requests": "_rq", "httpx": "_rq", "loguru": "_lg"}
_ANALYTICS_SHIM_OBJ = {"pandas": "_pd", "bs4": "_bs4", "openai": "_openai",
                       "qdrant_client.models": "_qdrant_models"}
# ponytail: Monty ignores __bool__, so `if resp:` is rewritten to `_t(resp)` on the same line; `x = r or y` is not.
# The response-assignment regex itself is built per-script in _rewrite(), since it must follow whatever
# alias a script's own `import requests as r` / `from requests import get as g` bound.
_MAX_HELPER_CALLS = int(os.environ.get("SCRIPT_MAX_HELPER_CALLS", 10000))


def to_monty(v):
    """Host value -> something Monty can take. Unknown types become str."""
    if v is None or isinstance(v, (bool, int, float, str, bytes, _dt.date, _dec.Decimal)):  # datetime is a date
        return v
    if isinstance(v, dict):
        return {str(k): to_monty(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set, frozenset)):
        return [to_monty(x) for x in v]
    return str(v)


def is_script_error(exc):
    """Errors whose message the script author may see. Library errors (Mongo, HTTP) are logged and redacted."""
    return isinstance(exc, _AUTHOR_ERRORS) or type(exc).__module__ == "builtins"


def _host_function(fn, deadline, state):
    def call(*args, **kwargs):
        if time.monotonic() >= deadline:
            state["timeout"] = True
            raise RuntimeError("time limit")
        try:
            return to_monty(fn(*args, **kwargs))
        except Exception as e:
            if is_script_error(e):  # AppException and builtin errors keep their message, as before Monty
                raise (type(e) if type(e).__name__ in _BUILTIN_ERRORS else Exception)(str(e))
            ref = uuid.uuid4().hex[:12]
            logger.exception("Script helper failed (ref: {}): {}", ref, e)
            raise RuntimeError(f"Helper failed (ref: {ref})")
    return call


def _http_request(deadline):
    def http_request(method, url, **opts):
        from kairon.shared.pyscript.script_http import _request

        unknown = set(opts) - set(_HTTP_OPTS)
        if unknown:
            raise AppException(f"http option '{sorted(unknown)[0]}' is not supported in callback scripts")
        # ponytail: a blocking DNS or socket read cannot be interrupted from here; the worker kill ends the script,
        # and each request is capped at 30s or the time left.
        timeout = max(min(_HTTP_CALL_TIMEOUT, deadline - time.monotonic()), 0.1)
        response = _request(method, url, timeout=timeout, **opts)
        text = response.text
        try:
            body = _json.loads(text)
        except ValueError:
            body = None
        # raw bytes, not text.encode(): the body may not be UTF-8 (images, other encodings), and
        # re-encoding the decoded text would silently corrupt it.
        return {"status_code": response.status_code, "headers": dict(response.headers), "text": text,
                "content": response.content, "json": body}
    return http_request


def _modules(deadline, state, analytics=False):
    modules = {
        "_host": monty.ExternalModule({"http_request": _host_function(_http_request(deadline), deadline, state)}),
        "orjson": monty.ExternalModule(orjson_compat.MODULE),
        "html": monty.ExternalModule({"escape": _html.escape, "unescape": _html.unescape}),
        "string": monty.ExternalModule({n: getattr(_string, n) for n in (
            "ascii_letters", "ascii_lowercase", "ascii_uppercase", "digits", "hexdigits", "octdigits",
            "punctuation", "printable", "whitespace")}),
    }
    if analytics:
        modules["polars"] = monty.ExternalModule(polars_host.module())
        modules["_pl"] = monty.ExternalModule(
            {n: _host_function(f, deadline, state) for n, f in pandas_shim.HOST.items()})
    return modules


# --- source rewrites: same line only, so error line numbers hold. Strings and comments are left alone.

def _fstring_literal_spans(text, base_start):
    """Absolute spans of an f-string token's literal text only, leaving each top-level {expr}
    region open to rewriting. `{{`/`}}` are literal braces, not expressions."""
    spans = []
    i, lit_start, n = 0, 0, len(text)
    while i < n:
        if text[i] in "{}" and i + 1 < n and text[i + 1] == text[i]:
            i += 2
            continue
        if text[i] == "{":
            spans.append((lit_start, i))
            depth, i = 1, i + 1
            while i < n and depth:
                if text[i] == "{":
                    depth += 1
                elif text[i] == "}":
                    depth -= 1
                i += 1
            lit_start = i
            continue
        i += 1
    spans.append((lit_start, n))
    return [(base_start + s, base_start + e) for s, e in spans if e > s]


def _protected(source):
    """Sorted (start, end) character spans of string literals and comments."""
    try:
        starts = [0]
        for line in io.StringIO(source).readlines():
            starts.append(starts[-1] + len(line))
        spans = []
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            start = starts[tok.start[0] - 1] + tok.start[1]
            end = starts[tok.end[0] - 1] + tok.end[1]
            # a pre-3.12 f-string is one STRING token whose {expressions} are code: leave those rewritable
            is_fstring = tok.type == tokenize.STRING and "f" in re.match(r"\w*", tok.string).group(0).lower()
            if tok.type == tokenize.COMMENT or getattr(tokenize, "FSTRING_MIDDLE", -1) == tok.type or \
                    (tok.type == tokenize.STRING and not is_fstring):
                spans.append((start, end))
            elif is_fstring:
                spans.extend(_fstring_literal_spans(tok.string, start))
        return sorted(spans)
    except (tokenize.TokenError, SyntaxError, IndexError):
        return []


def _inside(spans, pos):
    i = bisect.bisect_right(spans, (pos, float("inf"))) - 1
    return i >= 0 and pos < spans[i][1]


def _sub(pattern, repl, source):
    spans = _protected(source)

    def apply(m):
        if _inside(spans, m.start()):
            return m.group(0)
        return repl(m) if callable(repl) else m.expand(repl)
    return pattern.sub(apply, source)


def _from_shim(m, shims, resp_methods):
    if m.group(2) not in shims:
        return m.group(0)
    obj = shims[m.group(2)]
    is_resp_module = m.group(2) in ("requests", "httpx")
    pairs = []
    for item in (n.strip() for n in m.group(3).strip("()").split(",") if n.strip()):
        name, _, alias = item.partition(" as ")
        bound = alias.strip() or name.strip()
        pairs.append((bound, name.strip()))
        if is_resp_module:
            resp_methods.add(bound)
    return (f"{m.group(1)}{', '.join(a for a, _ in pairs)} = "
            f"{', '.join(f'{obj}.{n}' for _, n in pairs)}{m.group(4)}")


def _import_line(m, shims, resp_modules):
    """`import datetime, requests as r` -> `import datetime; r = _rq`."""
    keep, replaced = [], []
    for item in (i.strip() for i in m.group(2).split(",")):
        name, _, alias = item.partition(" as ")
        if name.strip() in shims:
            bound = alias.strip() or name.strip()
            replaced.append(f"{bound} = {shims[name.strip()]}")
            if name.strip() in ("requests", "httpx"):
                resp_modules.add(bound)
        else:
            keep.append(item)
    if not replaced:
        return m.group(0)
    return m.group(1) + "; ".join(([f"import {', '.join(keep)}"] if keep else []) + replaced) + m.group(3)


def _rewrite(source, analytics=False):
    shims = {**_SHIM_OBJ, **(_ANALYTICS_SHIM_OBJ if analytics else {})}
    # The names requests/httpx/httpx.get are rewritten to may be aliased (`import requests as r`,
    # `from requests import get as g`); these two sets track what each script actually bound them to,
    # so `if resp:` truthiness rewriting (below) still finds a response assigned through an alias.
    resp_modules, resp_methods = {"requests", "httpx", "_rq"}, set()
    source = _sub(_IMPORT_LINE, lambda m: _import_line(m, shims, resp_modules), source)
    source = _sub(_FROM_SHIM, lambda m: _from_shim(m, shims, resp_methods), source)
    source = _sub(_UTCNOW, ".now(_tz_utc).replace(tzinfo=None)", source)
    resp_assign = re.compile(r"^[ \t]*(\w+)[ \t]*=[ \t]*(?:" + "|".join(map(re.escape, resp_modules)) +
                              r")\.(?:get|post|put|patch|delete|head|options|request)\(", re.M)
    names = {m.group(1) for m in resp_assign.finditer(source)}
    if resp_methods:
        method_assign = re.compile(r"^[ \t]*(\w+)[ \t]*=[ \t]*(?:" +
                                    "|".join(map(re.escape, resp_methods)) + r")\(", re.M)
        names |= {m.group(1) for m in method_assign.finditer(source)}
    if names:
        cond = re.compile(r"\b((?:if|elif|while)(?!\w)[ \t(]*(?:not\b[ \t(]*)?)(" +
                          "|".join(map(re.escape, names)) + r")\b([ \t)]*:)")
        source = _sub(cond, lambda m: f"{m.group(1)}_t({m.group(2)}){m.group(3)}", source)
    return source


# --- reading the script's variables back

def _top_level_names(source):
    """Names the script binds at module level. Monty has no globals(), so the runner asks for them by name."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    names = set()

    def visit(node):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda,
                             ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            return
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names.add(node.name)
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    return {n for n in names if not n.startswith("__")}


def _result_snippet(names):
    body = "".join(f"try:\n    if __kt_keep({n}):\n        __kt_r[{n!r}] = {n}\nexcept NameError:\n    pass\n"
                   for n in sorted(names))
    return "__kt_r = {}\n" + body + "__kt_r"


# --- errors

def _script_lines(e):
    return [f for f in e.traceback() if f.filename == _SCRIPT_FEED]


def _line_detail(source_lines, line, detail):
    code = source_lines[line - 1].strip() if 1 <= line <= len(source_lines) else ""
    return f"Error on Line {line}:\n    Code: {code}\n    Detail: {detail}"


def _error(e, source, timeout, state):
    """Map a Monty failure to an AppException with the script line."""
    if state.get("timeout") or state.get("watchdog") or isinstance(e, monty.MontyCrashedError):
        if state.get("timeout") or state.get("watchdog"):
            return AppException(f"Script exceeded the {timeout}s time limit")
        return AppException("Script terminated unexpectedly (memory limit or a crash)")
    lines = source.splitlines()
    if isinstance(e, monty.MontySyntaxError):
        frames = e.traceback()
        message = f"Script execution error: SyntaxError: {e.display('msg')}"
        if frames:
            message += "\n" + _line_detail(lines, frames[-1].line, f"SyntaxError: {e.display('msg')}")
        return AppException(message)
    if not isinstance(e, monty.MontyRuntimeError):
        logger.error("Script runner failed: {}", e)
        return AppException("Script runner unavailable")
    kind, _, msg = str(e).partition(": ")
    kind = kind.splitlines()[-1] if kind else kind
    if kind == "TimeoutError":
        return AppException(f"Script exceeded the {timeout}s time limit")
    if kind == "MemoryError":
        return AppException("Script terminated unexpectedly (memory limit or a crash)")
    if kind == "ModuleNotFoundError":
        kind = "ImportError"
    detail = f"{kind}: {msg}"
    message = f"Script execution error: {detail}"
    frames = _script_lines(e)
    if frames:
        message += "\n" + _line_detail(lines, frames[0].line, detail)
    return AppException(message)


def _reject_os(source):
    """Refuse `import os`. Monty's `os` is built in and cannot be overridden, so the source is checked.

    `exec` and `eval` are refused too: they can import from a string this check never sees.
    """
    try:
        nodes = list(ast.walk(ast.parse(source)))
    except SyntaxError:
        # The host cannot parse it but Monty might: refuse by word, else let Monty report the syntax error.
        if re.search(r"\b(os|exec|eval)\b", unicodedata.normalize("NFKC", source)):
            raise AppException("Script execution error: 'os', 'exec' and 'eval' are not allowed")
        return
    for node in nodes:
        modules = []
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules = [node.module or ""]
        elif isinstance(node, ast.Name) and node.id in ("exec", "eval"):
            raise AppException(f"Script execution error: '{node.id}' is not allowed")
        if any(module.split(".")[0] == "os" for module in modules):
            raise AppException("Script execution error: ImportError: import of 'os' is not allowed")


def run(source, objects, timeout, prelude="", analytics=False):
    """Run `source`. `objects` is a dict of name -> value or callable; callables become host helpers.
    Returns the script's module-level variables (functions and modules dropped)."""
    _reject_os(source)
    deadline = time.monotonic() + timeout
    state = {}
    helpers = {n: _host_function(v, deadline, state) for n, v in objects.items()
               if callable(v) and not isinstance(v, type)}
    inputs = {n: to_monty(v) for n, v in objects.items()
              if not callable(v) and not isinstance(v, ModuleType) and n.isidentifier()}
    names = _top_level_names(source) | set(inputs)
    budget = max(deadline - time.monotonic(), 0.1)
    limits = {"max_feed_duration_secs": budget, "max_turn_duration_secs": budget,
              "max_suspensions": _MAX_HELPER_CALLS}
    try:
        with monty.Monty(max_checkouts_per_worker=1) as pool, \
                pool.checkout(limits=limits, external_modules=_modules(deadline, state, analytics)) as session:
            # Monty excludes time.sleep from its own limits, so the worker is killed at the deadline.
            pid = session.worker_pid

            def expire():
                state["watchdog"] = True
                try:
                    os.kill(pid, signal.SIGKILL)
                except (OSError, TypeError):
                    pass

            timer = threading.Timer(budget, expire)
            timer.daemon = True
            timer.start()
            try:
                quiet = {"print_callback": lambda stream, text: None}  # no mounts, no os handler: no file access
                session.feed_run(_PRELUDE + (_ANALYTICS_PRELUDE if analytics else "") + prelude, **quiet)
                session.feed_run(_rewrite(source, analytics), inputs=inputs, external_lookup=helpers, **quiet)
                result = session.feed_run(_result_snippet(names), **quiet)
            finally:
                timer.cancel()
    except monty.MontyError as e:
        raise _error(e, source, timeout, state) from None
    # An input the script never changed keeps its host object (helpers may have mutated it through a closure).
    # `==` alone is not enough: True == 1 and 1.0 == 1, so a script reassigning a slot to a different type
    # of the same value would be missed and the stale host object returned instead.
    return {k: objects[k] if k in inputs and _unchanged(v, inputs[k]) else v for k, v in result.items()}


def _unchanged(a, b):
    """Whether a script's result `a` is indistinguishable from the original input `b`, type included."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_unchanged(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_unchanged(x, y) for x, y in zip(a, b))
    return a == b

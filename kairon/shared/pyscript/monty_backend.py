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
    # so response truthiness rewriting still finds a response assigned through an alias.
    resp_modules, resp_methods = {"requests", "httpx", "_rq"}, set()
    source = _sub(_IMPORT_LINE, lambda m: _import_line(m, shims, resp_modules), source)
    source = _sub(_FROM_SHIM, lambda m: _from_shim(m, shims, resp_methods), source)
    source = _sub(_UTCNOW, ".now(_tz_utc).replace(tzinfo=None)", source)
    return _rewrite_truth(source, resp_modules, resp_methods)


_HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options", "request")


def _rewrite_truth(source, modules, methods):
    """Monty ignores `__bool__`, so a `_Response` is always truthy. `_t` uses `.ok`.

    Statement `if`/`elif`/`while` were the only forms rewritten before. A ternary, `or`,
    `and`, `not`, or a later alias (`s = resp`) still took the success path on HTTP failure.
    `resp or fallback` must stay the response object when the call succeeded.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return _rewrite_if_regex(source, modules, methods)
    names = _response_names(tree, modules, methods)
    if not names:
        return source
    try:
        return _rewrite_truth_ast(source, tree, names)
    except (SyntaxError, ValueError, TypeError):
        return _rewrite_if_regex(source, modules, methods)


def _response_call(node, modules, methods):
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Attribute) and func.attr in _HTTP_METHODS and isinstance(func.value, ast.Name):
        return func.value.id in modules
    return isinstance(func, ast.Name) and func.id in methods


def _response_names(tree, modules, methods):
    """Names that can hold an HTTP response, including after a later plain assignment.

    `_t` uses `bool` for any other value, so one response assignment is enough.
    Requiring every assignment to be a response let `r = None` after `if r` skip the check.
    """
    assigns = {}

    def record(target, value):
        if isinstance(target, ast.Name) and value is not None:
            assigns.setdefault(target.id, []).append(value)

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                record(target, node.value)
        elif isinstance(node, ast.AnnAssign):
            record(node.target, node.value)
        elif isinstance(node, ast.NamedExpr):
            record(node.target, node.value)
    names = set()
    changed = True
    while changed:
        changed = False
        for name, values in assigns.items():
            if name in names or not values:
                continue
            if any(_response_call(v, modules, methods) or (isinstance(v, ast.Name) and v.id in names) for v in values):
                names.add(name)
                changed = True
    return names


def _chars_for_bytes(line, byte_off):
    """Character index of a UTF-8 byte offset on one line."""
    if byte_off <= 0:
        return 0
    raw = line.encode("utf-8")
    if byte_off >= len(raw):
        return len(line)
    return len(raw[:byte_off].decode("utf-8"))


def _outer_parens(text):
    depth = 0
    for index, char in enumerate(text):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index == len(text) - 1
    return False


def _group(text):
    """Keep a rebuilt operand in its original grouping. A bare name or literal needs no extra parentheses."""
    text = text.strip()
    if text[:1] == "(" and text[-1:] == ")" and _outer_parens(text):
        return text
    if text.isidentifier():
        return text
    if len(text) >= 2 and text[0] in ("'", '"') and text[-1] == text[0]:
        return text
    body = text[1:] if text[:1] == "-" else text
    if body.replace(".", "", 1).isdigit():
        return text
    return f"({text})"


def _rewrite_truth_ast(source, tree, names):
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    lines = source.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))

    def span(node):
        if getattr(node, "end_lineno", None) is None:
            raise ValueError("node has no end position")
        # col_offset is a UTF-8 byte index. The source slice is by character.
        start = offsets[node.lineno - 1] + _chars_for_bytes(lines[node.lineno - 1], node.col_offset)
        end = offsets[node.end_lineno - 1] + _chars_for_bytes(lines[node.end_lineno - 1], node.end_col_offset)
        return start, end

    def seg(node):
        start, end = span(node)
        return source[start:end]

    def in_bool(node):
        parent = parents.get(node)
        if parent is None:
            return False
        if isinstance(parent, (ast.If, ast.While, ast.IfExp, ast.Assert)) and parent.test is node:
            return True
        if isinstance(parent, ast.UnaryOp) and isinstance(parent.op, ast.Not):
            return True
        if isinstance(parent, ast.comprehension) and node in parent.ifs:
            return True
        if isinstance(parent, ast.BoolOp) and node in parent.values and in_bool(parent):
            return True
        return False

    def tests_response(node):
        """Whether this expression's truth value depends on a response that is not the final `or`/`and` result."""
        if isinstance(node, ast.Name):
            return node.id in names
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return tests_response(node.operand)
        if isinstance(node, ast.BoolOp):
            return any(tests_response(value) for value in node.values[:-1])
        return False

    def value_boolop(node):
        parts = [value_boolop(value) if isinstance(value, ast.BoolOp) and not in_bool(value) and tests_response(value)
                 else seg(value) for value in node.values]
        expr = parts[-1]
        is_or = isinstance(node.op, ast.Or)
        for index in range(len(node.values) - 2, -1, -1):
            operand, left = node.values[index], parts[index]
            if isinstance(operand, ast.Name) and operand.id in names:
                expr = (f"({_group(left)} if _t({operand.id}) else {_group(expr)})" if is_or
                        else f"({_group(expr)} if _t({operand.id}) else {_group(left)})")
                continue
            if (isinstance(operand, ast.UnaryOp) and isinstance(operand.op, ast.Not)
                    and isinstance(operand.operand, ast.Name) and operand.operand.id in names):
                left = f"(not _t({operand.operand.id}))"
            joiner = " or " if is_or else " and "
            expr = f"({_group(left)}{joiner}{_group(expr)})"
        return expr

    replacements = []
    consumed = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.BoolOp) or in_bool(node) or not tests_response(node):
            continue
        parent = parents.get(node)
        if isinstance(parent, ast.BoolOp) and not in_bool(parent) and tests_response(parent):
            continue
        text = value_boolop(node)
        if text == seg(node):
            continue
        replacements.append((*span(node), text))
        consumed.update(id(child) for child in ast.walk(node))
    for node in ast.walk(tree):
        if id(node) in consumed:
            continue
        if isinstance(node, ast.Name) and node.id in names and in_bool(node):
            replacements.append((*span(node), f"_t({node.id})"))
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "bool"
              and len(node.args) == 1 and not node.keywords and isinstance(node.args[0], ast.Name)
              and node.args[0].id in names):
            replacements.append((*span(node), f"_t({node.args[0].id})"))
        elif (isinstance(node, ast.NamedExpr) and in_bool(node) and isinstance(node.target, ast.Name)
              and node.target.id in names):
            replacements.append((*span(node), f"(({seg(node)}) and _t({node.target.id}))"))
    if not replacements:
        return source
    replacements.sort()
    chunks, cursor = [], 0
    for start, end, text in replacements:
        if start < cursor:
            continue
        chunks.append(source[cursor:start])
        chunks.append(text)
        cursor = end
    chunks.append(source[cursor:])
    return "".join(chunks)


def _rewrite_if_regex(source, modules, methods):
    """Statement-only fallback when the script is not valid CPython syntax."""
    resp_assign = re.compile(r"^[ \t]*(\w+)[ \t]*=[ \t]*(?:" + "|".join(map(re.escape, modules)) +
                              r")\.(?:" + "|".join(_HTTP_METHODS) + r")\(", re.M)
    names = {m.group(1) for m in resp_assign.finditer(source)}
    if methods:
        method_assign = re.compile(r"^[ \t]*(\w+)[ \t]*=[ \t]*(?:" + "|".join(map(re.escape, methods)) + r")\(", re.M)
        names |= {m.group(1) for m in method_assign.finditer(source)}
    if not names:
        return source
    cond = re.compile(r"\b((?:if|elif|while)(?!\w)[ \t(]*(?:not\b[ \t(]*)?)(" +
                      "|".join(map(re.escape, names)) + r")\b([ \t)]*:)")
    return _sub(cond, lambda m: f"{m.group(1)}_t({m.group(2)}){m.group(3)}", source)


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
    raw = {k: objects[k] if k in inputs and _unchanged(v, inputs[k]) else v for k, v in result.items()}
    # __kt_keep runs inside the sandbox, so the script can replace it. A frame wrapped in a list has
    # type `list` and would pass that check, then come back as the live host object.
    return {k: v for k, v in raw.items() if not _blocked_result(v)}


_DROP_TYPE_NAMES = {"function", "module", "type", "builtin_function_or_method", "method"}
_DROP_TYPE_SUFFIX = ("DataFrame", "Series", "Expr", "GroupBy", "When", "Then", "NameSpace")
# Monty decodes a sandbox function or module to a string of this shape once it has crossed to the host.
_OPAQUE_REPR = re.compile(r"^<(?:function \S+ at 0x[0-9a-f]+|module '[^']*')>$")


def _live_host_object(value, seen):
    if id(value) in seen or isinstance(value, (str, bytes, int, float, bool, type(None))):
        return False
    seen.add(id(value))
    if isinstance(value, (monty.ExternalModule, ModuleType)):
        return True
    if isinstance(value, dict):
        return any(_live_host_object(item, seen) for item in value.values())
    if isinstance(value, (list, tuple, set, frozenset)):
        return any(_live_host_object(item, seen) for item in value)
    name = type(value).__name__
    return (name.startswith("_") or name in _DROP_TYPE_NAMES or name.endswith(_DROP_TYPE_SUFFIX)
            or callable(value))


def _blocked_result(value):
    if isinstance(value, str) and _OPAQUE_REPR.match(value):
        return True
    return _live_host_object(value, set())


def _unchanged(a, b):
    """Whether a script's result `a` is indistinguishable from the original input `b`, type included."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_unchanged(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_unchanged(x, y) for x, y in zip(a, b))
    return a == b

import inspect
import ipaddress
import os
import re
import socket
from urllib.parse import urlsplit

from kairon.exceptions import AppException

_MISSING = object()
_SAFE_EVENT_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_SAFE_LLM_TYPE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SAFE_COLLECTION = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SAFE_MODEL_ID = re.compile(r"^[A-Za-z0-9._:/-]{1,100}$")
MAX_SOURCE_BYTES = int(os.environ.get("SCRIPT_MAX_SOURCE_BYTES", 100_000))


def reject_unsafe_event_id(event_id):
    """Reject an event id that can change the event-server path."""
    if not isinstance(event_id, str) or not _SAFE_EVENT_ID.fullmatch(event_id):
        raise AppException("Event id is not allowed")


def reject_unsafe_llm_type(llm_type):
    """Reject an LLM provider segment that can change the bot in the path."""
    if not isinstance(llm_type, str) or not _SAFE_LLM_TYPE.fullmatch(llm_type):
        raise AppException("LLM type is not allowed")


def reject_unsafe_collection_name(name):
    """Reject a vector collection name that can change the Qdrant path or reach another bot's collection."""
    if not isinstance(name, str) or not _SAFE_COLLECTION.fullmatch(name):
        raise AppException("Collection name is not allowed")


def reject_oversize_source(source_code):
    """Refuse a script too large to compile cheaply."""
    if isinstance(source_code, str) and len(source_code.encode("utf-8", "ignore")) > MAX_SOURCE_BYTES:
        raise AppException(f"Script exceeds {MAX_SOURCE_BYTES} bytes")


def reject_unsafe_model_id(model_id):
    """Reject a model id with odd characters; SCRIPT_ALLOWED_MODELS (comma list) pins it to an allowlist."""
    if not isinstance(model_id, str) or not _SAFE_MODEL_ID.fullmatch(model_id):
        raise AppException("Model id is not allowed")
    allowed = [m.strip() for m in os.environ.get("SCRIPT_ALLOWED_MODELS", "").split(",") if m.strip()]
    if allowed and model_id not in allowed:
        raise AppException("Model id is not allowed")


def reject_unsafe_input_source(source):
    """Allow only http(s) URLs whose host resolves to public IPs; the LLM service fetches it for us.

    ponytail: resolve-then-fetch leaves a DNS-rebind gap, the fetch happens in the LLM service.
    """
    parts = urlsplit(source) if isinstance(source, str) else None
    if not parts or parts.scheme not in ("http", "https") or not parts.hostname:
        raise AppException("Input source must be an http(s) URL")
    try:
        addrs = {ai[4][0] for ai in socket.getaddrinfo(parts.hostname, parts.port or 443)}
    except OSError:
        raise AppException("Input source host cannot be resolved")
    if not addrs or not all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addrs):
        raise AppException("Input source must be a public address")


def bind_script_args(fn, **bound):
    """Lock arguments so callback script code cannot replace them.

    Positional arguments fill only the parameters that are not pinned, so the script-facing signature
    omits them: `get_embedding(text, user, llm_type)` stays that whatever slot `bot` has. Unpinned parameters
    take positional or keyword arguments; a pinned name passed by keyword must equal the pinned value.
    """
    try:
        sig = inspect.signature(fn).parameters.values()
        free = [p.name for p in sig if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) and p.name not in bound]
        var_positional = any(p.kind is p.VAR_POSITIONAL for p in sig)
    except (TypeError, ValueError):
        free, var_positional = [], True  # unknown signature: pass positionals through untouched

    def wrapper(*args, **kwargs):
        for key, value in bound.items():
            supplied = kwargs.pop(key, _MISSING)
            if supplied is not _MISSING and supplied != value:
                raise AppException(f"'{key}' cannot be overridden in callback scripts")
        if len(args) > len(free) and not var_positional:
            raise TypeError(f"{fn.__name__}() takes {len(free)} positional arguments but {len(args)} were given")
        if var_positional:
            return fn(*args, **bound, **kwargs)
        for name, arg in zip(free, args):
            if name in kwargs:
                raise TypeError(f"{fn.__name__}() got multiple values for argument '{name}'")
            kwargs[name] = arg
        return fn(**bound, **kwargs)

    return wrapper


def _plain_sender(value):
    """Ids may be plain or encrypted; compare the decrypted form."""
    from kairon import Utility
    try:
        return Utility.decrypt_message(value)
    except Exception:
        return value


def pin_sender(fn, sender):
    """Lock sender_id to the conversation's sender. No sender in the event: script supplies it."""
    if not sender:
        return fn
    pinned = _plain_sender(sender)

    def wrapper(*args, **kwargs):
        if args:
            supplied = args[0]
        elif "sender_id" in kwargs:
            supplied = kwargs["sender_id"]
        else:
            return fn(sender, **kwargs)
        if not isinstance(supplied, str) or _plain_sender(supplied) != pinned:
            raise AppException("'sender_id' must be the conversation's sender in callback scripts")
        return fn(*args, **kwargs)

    return wrapper


# Read-only query operators scripts may use in filters. $where, $expr, $function, $lookup and the rest stay rejected.
_FILTER_OPERATORS = frozenset({
    "$in", "$nin", "$eq", "$ne", "$gt", "$gte", "$lt", "$lte", "$and", "$or", "$nor", "$not",
    "$regex", "$options", "$exists", "$elemMatch", "$all", "$size",
})


QUERY_MAX_MS = int(os.environ.get("SCRIPT_QUERY_MAX_MS", 5000))
_MAX_REGEX_CHARS = 200
try:
    import re._parser as _sre_parser  # Python >= 3.11
except ImportError:
    import sre_parse as _sre_parser  # Python <= 3.10
_REPEAT_OPS = {_sre_parser.MAX_REPEAT, _sre_parser.MIN_REPEAT}


def _contains_repeat_or_branch(items):
    """Whether a quantified group's own body holds another quantifier or an alternation — the
    structures behind catastrophic backtracking, e.g. (a+)+, (?:(a+))*, (a|a)*."""
    for op, av in items:
        if op in _REPEAT_OPS or op is _sre_parser.BRANCH:
            return True
        if op is _sre_parser.SUBPATTERN and _contains_repeat_or_branch(av[-1]):
            return True
    return False


def _iter_repeat_bodies(items):
    """Yield every quantified group's body, at any nesting depth."""
    for op, av in items:
        if op in _REPEAT_OPS:
            body = av[2]
            yield body
            yield from _iter_repeat_bodies(body)
        elif op is _sre_parser.SUBPATTERN:
            yield from _iter_repeat_bodies(av[-1])
        elif op is _sre_parser.BRANCH:
            for branch in av[1]:
                yield from _iter_repeat_bodies(branch)


def _reject_regex(pattern):
    if not isinstance(pattern, str) or len(pattern) > _MAX_REGEX_CHARS:
        raise AppException("Regex pattern is not allowed in callback scripts")
    try:
        parsed = _sre_parser.parse(pattern).data
    except re.error:
        raise AppException("Regex pattern is not allowed in callback scripts")
    if any(_contains_repeat_or_branch(body) for body in _iter_repeat_bodies(parsed)):
        raise AppException("Regex pattern is not allowed in callback scripts")


def _reject_filter_node(value, reserved_keys, top):
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "$regex":
                _reject_regex(item)
            if not isinstance(key, str) or (key.startswith("$") and key not in _FILTER_OPERATORS) or (top and key in reserved_keys):
                raise AppException(f"Filter key '{key}' is not allowed in callback scripts")
            _reject_filter_node(item, reserved_keys, False)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_filter_node(item, reserved_keys, False)


def reject_script_filter(filters, reserved):
    """Reject tenant keys and Mongo operators in a script-supplied filter."""
    if not filters:
        return
    if not isinstance(filters, dict):
        raise AppException("Filter must be a dict")
    _reject_filter_node(filters, set(reserved), True)


_LINE_BREAKS = ("\r", "\n", "\x0b", "\x0c", "\x85", "\u2028", "\u2029")
_ENDPOINT_KEYS = {"api_base", "base_url"}
MAX_ANALYTICS_RECORDS = 500
MAX_ANALYTICS_RECORD_CHARS = 256 * 1024


def reject_dollar_keys(value):
    """Reject Mongo operator keys at any depth in data a script writes."""
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str) and key.startswith("$"):
                raise AppException(f"Key '{key}' is not allowed in callback scripts")
            reject_dollar_keys(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            reject_dollar_keys(item)


def reject_line_breaks(value, label):
    """Block header injection through CR, LF and the Unicode line separators."""
    if not isinstance(value, str) or any(c in value for c in _LINE_BREAKS):
        raise AppException(f"'{label}' is not allowed")


def strip_endpoint_keys(value):
    """Drop script-supplied base URL keys from an LLM body, at any depth, any case."""
    if isinstance(value, dict):
        return {k: strip_endpoint_keys(v) for k, v in value.items()
                if not (isinstance(k, str) and k.lower() in _ENDPOINT_KEYS)}
    if isinstance(value, (list, tuple)):
        return [strip_endpoint_keys(v) for v in value]
    return value


def limit_calls(fn, limit, label="calls"):
    """Allow at most `limit` calls per script execution."""
    count = [0]

    def wrapper(*args, **kwargs):
        count[0] += 1
        if count[0] > limit:
            raise AppException(f"At most {limit} {label} are allowed per execution")
        return fn(*args, **kwargs)

    return wrapper


def pin_order_owner(fn, sender, bot):
    """Only orders placed by the conversation's sender. No sender in the event: unrestricted, as before."""
    if not sender:
        return fn
    pinned = _plain_sender(sender)

    def wrapper(order_id=None, *args, **kwargs):
        from bson import ObjectId
        from bson.errors import InvalidId
        from kairon.shared.data.data_objects import OrderDetails
        try:
            order = OrderDetails.objects(bot=bot, id=ObjectId(order_id)).only("sender_id").first()
        except (InvalidId, TypeError):
            order = None
        if not order or order.sender_id != pinned:
            raise AppException("Order not found")
        return fn(order_id, *args, **kwargs)

    return wrapper


def max_pending_jobs():
    return int(os.environ.get("SCHEDULE_MAX_PENDING_JOBS", 100))


def max_script_emails():
    return int(os.environ.get("SCRIPT_MAX_EMAILS", 10))

"""Line-JSON RPC between the credential-holding runner and the script worker.

The worker holds no database, LLM or SMTP access: every helper call is sent here and runs in the runner
with its bot/user bindings already applied. Only a few plain types cross the socket, so nothing the
script sends can be unpickled or executed on this side.
"""
import json
import socket
from datetime import date, datetime
from decimal import Decimal

from bson import ObjectId

from kairon.exceptions import AppException

MAX_MESSAGE_BYTES = 16 * 1024 * 1024
_TAG = "__kt__"


def _encode(value):
    if isinstance(value, datetime):
        return {_TAG: "dt", "v": value.isoformat()}
    if isinstance(value, date):
        return {_TAG: "d", "v": value.isoformat()}
    if isinstance(value, Decimal):
        return {_TAG: "dec", "v": str(value)}
    if isinstance(value, ObjectId):
        return {_TAG: "oid", "v": str(value)}
    if isinstance(value, (set, frozenset)):
        return list(value)
    # ponytail: anything else (rare) crosses as its string form, as the analytics result already does.
    return str(value)


_DECODERS = {
    "dt": datetime.fromisoformat,
    "d": date.fromisoformat,
    "dec": Decimal,
    "oid": ObjectId,
}


def _decode(obj):
    if len(obj) == 2 and obj.get(_TAG) in _DECODERS and isinstance(obj.get("v"), str):
        return _DECODERS[obj[_TAG]](obj["v"])
    return obj


def _dumps(message):
    return (json.dumps(message, default=_encode) + "\n").encode()


def _loads(line):
    return json.loads(line, object_hook=_decode)


def serve(sock, handlers):
    """Answer worker calls until the worker closes its end. Runs in the runner, which holds the credentials."""
    stream = sock.makefile("rwb")
    try:
        while True:
            line = stream.readline(MAX_MESSAGE_BYTES + 1)
            if not line:
                return
            if len(line) > MAX_MESSAGE_BYTES:
                stream.write(_dumps({"ok": False, "error": "Request is too large"}))
                stream.flush()
                return
            try:
                request = _loads(line)
                handler = handlers.get(request.get("fn"))
                if handler is None:
                    raise AppException("Unknown helper")
                value = handler(*request.get("args", ()), **request.get("kwargs", {}))
                reply = {"ok": True, "value": value}
            except AppException as exc:
                reply = {"ok": False, "app": True, "error": str(exc)}
            except Exception as exc:
                reply = {"ok": False, "error": str(exc)}
            stream.write(_dumps(reply))
            stream.flush()
    except (OSError, ValueError):
        return
    finally:
        try:
            stream.close()
        except OSError:
            pass


class RpcClient:
    """Worker side: turns a helper call into one request on the inherited socket."""

    def __init__(self, fd):
        self._sock = socket.socket(fileno=fd)
        self._stream = self._sock.makefile("rwb")

    def call(self, name, args, kwargs):
        self._stream.write(_dumps({"fn": name, "args": list(args), "kwargs": kwargs}))
        self._stream.flush()
        line = self._stream.readline(MAX_MESSAGE_BYTES + 1)
        if not line:
            raise AppException("Helper connection closed")
        reply = _loads(line)
        if reply.get("ok"):
            return reply.get("value")
        if reply.get("app"):
            raise AppException(reply.get("error"))
        raise RuntimeError(reply.get("error"))

    def proxy(self, name):
        return lambda *args, **kwargs: self.call(name, args, kwargs)

    def close(self):
        try:
            self._stream.close()
            self._sock.close()
        except OSError:
            pass

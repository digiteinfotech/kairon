"""orjson-shaped dumps/loads on msgspec, for callback scripts. orjson itself is not exposed to the sandbox.

Differences from orjson: UTC datetimes serialize with `Z`; bytes (base64), set (array) and Decimal (string)
serialize instead of raising TypeError. Only the four option flags below are supported.

JSONDecodeError is exported for parity with orjson's API, but Monty refuses `except <name>` for any
class not defined inside the sandbox itself ("catching classes that do not inherit from BaseException
is not allowed"), so a script cannot write `except orjson.JSONDecodeError:`. It is still a ValueError
(as the real orjson's is), and that subclass relationship does cross the boundary correctly, so a
script catches a decode failure with `except ValueError:`.
"""
import json as _json

import msgspec

OPT_INDENT_2 = 1
OPT_NON_STR_KEYS = 4  # msgspec stringifies int/float/date keys already, so this is accepted and a no-op
OPT_SORT_KEYS = 32
OPT_APPEND_NEWLINE = 1024
_SUPPORTED = OPT_INDENT_2 | OPT_NON_STR_KEYS | OPT_SORT_KEYS | OPT_APPEND_NEWLINE


class JSONDecodeError(_json.JSONDecodeError):
    pass


class JSONEncodeError(TypeError):
    pass


def dumps(obj, default=None, option=None):
    option = option or 0
    if option & ~_SUPPORTED:
        raise JSONEncodeError("unsupported option flag")
    try:
        out = msgspec.json.encode(obj, enc_hook=default, order="sorted" if option & OPT_SORT_KEYS else None)
    except (TypeError, ValueError, msgspec.MsgspecError) as e:
        raise JSONEncodeError(str(e)) from None
    if option & OPT_INDENT_2:
        out = msgspec.json.format(out, indent=2)
    return out + b"\n" if option & OPT_APPEND_NEWLINE else out


def loads(data):
    if not isinstance(data, (str, bytes, bytearray, memoryview)):
        raise JSONDecodeError("Input must be bytes, bytearray, memoryview or str", "", 0)
    try:
        return msgspec.json.decode(data)
    except (msgspec.DecodeError, UnicodeDecodeError) as e:
        doc = data if isinstance(data, str) else bytes(data).decode("utf-8", "replace")
        raise JSONDecodeError(str(e), doc, 0) from None


MODULE = {"dumps": dumps, "loads": loads, "JSONDecodeError": JSONDecodeError, "JSONEncodeError": JSONEncodeError,
          "OPT_INDENT_2": OPT_INDENT_2, "OPT_NON_STR_KEYS": OPT_NON_STR_KEYS, "OPT_SORT_KEYS": OPT_SORT_KEYS,
          "OPT_APPEND_NEWLINE": OPT_APPEND_NEWLINE}

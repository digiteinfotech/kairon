import importlib
import ipaddress
import socket
import sys
from types import ModuleType
from urllib.parse import urlparse, urlsplit

from AccessControl.unauthorized import Unauthorized
from RestrictedPython.Guards import raise_ as _missing_attr
from RestrictedPython.Guards import safer_getattr

import safehttpx

from kairon.exceptions import AppException

CLOUD_BLOCKED = "Cloud resource access is not allowed in callback scripts"

_METADATA_HOSTS = frozenset({
    "metadata",
    "metadata.google.internal",
    "metadata.goog",
    "instance-data",
    "instance-data.ec2.internal",
})

_CLOUD_SUFFIXES = (
    "amazonaws.com",
    "amazonaws.com.cn",
    "cloudfront.net",
    "googleapis.com",
    "google.internal",
    "googleusercontent.com",
    "cloud.google.com",
    "appspot.com",
    "cloudfunctions.net",
    "run.app",
    "azure.com",
    "azure.net",
    "azureedge.net",
    "azurewebsites.net",
    "windows.net",
    "microsoftonline.com",
    "oraclecloud.com",
    "aliyuncs.com",
    "aliyun.com",
    "digitaloceanspaces.com",
    "digitalocean.com",
    "myhuaweicloud.com",
    "tencentcloudapi.com",
    "tencentyun.com",
    "myqcloud.com",
    "tencentcos.cn",
    "ec2.internal",
    "compute.internal",
)
# Exact API hosts under a blocked suffix that tenant scripts legitimately call (storage and metadata hosts stay blocked).
_ALLOWED_HOSTS = frozenset({"maps.googleapis.com"})

# shortcut: safehttpx has no storage denylist. An unsigned GET to a public IP still connects.

_CLOUD_MODULES = frozenset({
    "boto3",
    "botocore",
    "aiobotocore",
    "s3transfer",
    "google",
    "googlemaps",
    "googleapiclient",
    "googlecloud",
    "azure",
    "msrest",
    "adal",
    "oci",
    "ibm_boto3",
    "minio",
    "urllib",
    "urllib3",
    "http",
    "socket",
})

# shortcut: safehttpx.is_public_ip misses Azure IMDS, and a host-internal allow must still miss ULA metadata. Drop when the library rejects these.
_METADATA_IPS = frozenset({
    ipaddress.ip_address("100.100.100.200"),
    ipaddress.ip_address("100.100.169.254"),
    ipaddress.ip_address("168.63.129.16"),
    ipaddress.ip_address("192.0.0.192"),
    ipaddress.ip_address("fd00:ec2::254"),
    ipaddress.ip_address("fd20:ce::254"),
    ipaddress.ip_address("fd00:c1::a9fe:a9fe"),
})


def _parse_ip(host):
    text = host.strip("[]")
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        pass
    if text.isdigit():
        try:
            return ipaddress.ip_address(int(text))
        except ValueError:
            pass
        if text.startswith("0"):
            try:
                return ipaddress.ip_address(int(text, 8))
            except ValueError:
                return None
        return None
    if text.lower().startswith("0x"):
        try:
            return ipaddress.ip_address(int(text, 16))
        except ValueError:
            return None
    parts = text.split(".")
    if len(parts) != 4:
        return None
    numbers = []
    for part in parts:
        try:
            if part.lower().startswith("0x"):
                number = int(part, 16)
            elif len(part) > 1 and part.startswith("0") and part.isdigit():
                number = int(part, 8)
            else:
                number = int(part, 10)
        except ValueError:
            return None
        if number > 255:
            return None
        numbers.append(number)
    try:
        return ipaddress.ip_address(".".join(str(number) for number in numbers))
    except ValueError:
        return None


def _unwrap(ip):
    mapped = getattr(ip, "ipv4_mapped", None)
    return mapped if mapped is not None else ip


def _candidate_ips(host):
    text = host.strip("[]")
    found = []
    parsed = _parse_ip(host)
    if parsed is not None:
        found.append(parsed)
    # _parse_ip keeps the decimal reading. A leading zero is also octal to the OS.
    if text.isdigit() and len(text) > 1 and text.startswith("0") and all(c in "01234567" for c in text):
        try:
            octal = ipaddress.ip_address(int(text, 8))
        except ValueError:
            octal = None
        if octal is not None and octal not in found:
            found.append(octal)
    return found


def _ip_blocked(ip, allow_internal):
    ip = _unwrap(ip)
    if ip.is_link_local or ip in _METADATA_IPS:
        return True
    # safehttpx is the public-address check. Documentation ranges are not public, so they are blocked.
    if safehttpx.is_public_ip(str(ip)):
        return False
    if allow_internal and (ip.is_private or ip.is_loopback):
        return False
    return True


def _resolve_ips(host):
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise AppException(CLOUD_BLOCKED)
    ips = []
    for info in infos:
        address = info[4][0].split("%", 1)[0]
        try:
            ips.append(ipaddress.ip_address(address))
        except ValueError:
            raise AppException(CLOUD_BLOCKED)
    if not ips:
        raise AppException(CLOUD_BLOCKED)
    return ips


def _storage_name(host):
    """Object-storage names, including internal endpoints on a private address."""
    for label in host.split("."):
        if label in {"s3", "minio", "oss", "cos", "obs", "blob"}:
            return True
        if label.startswith(("s3-", "s3e", "oss-", "cos-", "obs-", "minio")):
            return True
    return False


def _named_cloud(host):
    if host in _ALLOWED_HOSTS:
        return False
    if host in _METADATA_HOSTS or _storage_name(host):
        return True
    return any(host == suffix or host.endswith("." + suffix) for suffix in _CLOUD_SUFFIXES)


def _header_hostname(value):
    text = value.decode("ascii", "ignore") if isinstance(value, (bytes, bytearray)) else str(value)
    text = text.strip().split(",")[0].strip().rstrip(".")
    if text.startswith("["):
        end = text.find("]")
        return text[1:end].lower() if end != -1 else ""
    return text.split(":")[0].lower()


def reject_storage_headers(url, headers):
    """Block storage signatures and a Host header aimed at another name."""
    if not headers:
        return
    target = (urlparse(str(url)).hostname or "").lower().rstrip(".")
    for key, value in headers.items():
        name = str(key).lower()
        if name.startswith(("x-amz-", "x-oss-", "x-cos-", "x-ms-blob-")):
            raise AppException(CLOUD_BLOCKED)
        if name == "authorization":
            text = value.decode("ascii", "ignore") if isinstance(value, (bytes, bytearray)) else str(value)
            lowered = text.lower()
            if "aws4-hmac-sha256" in lowered or lowered.startswith(("aws ", "aws4-", "oss ")):
                raise AppException(CLOUD_BLOCKED)
        if name == "host":
            header_host = _header_hostname(value)
            if header_host and (header_host != target or _named_cloud(header_host)):
                raise AppException(CLOUD_BLOCKED)


def reject_cloud_url(url, allow_internal=False):
    """Reject internal hosts, metadata, and cloud storage.

    Returns the address to connect to. A host platform call may pass
    allow_internal so configured loopback stays reachable. Metadata,
    link-local, and cloud names stay blocked either way.
    """
    if not isinstance(url, str):
        raise AppException(CLOUD_BLOCKED)
    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise AppException(CLOUD_BLOCKED)
    query = (parsed.query or "").lower()
    if any(token in query for token in ("x-amz-", "x-oss-", "x-cos-", "awsaccesskeyid=", "q-sign-algorithm=")):
        raise AppException(CLOUD_BLOCKED)
    host = parsed.hostname
    if not host:
        raise AppException(CLOUD_BLOCKED)
    host = host.lower().rstrip(".")
    if _named_cloud(host):
        raise AppException(CLOUD_BLOCKED)
    candidates = _candidate_ips(host)
    if not candidates:
        candidates = _resolve_ips(host)
    for ip in candidates:
        if _ip_blocked(ip, allow_internal):
            raise AppException(CLOUD_BLOCKED)
    return str(_unwrap(candidates[0]))


def guard_prepared_action_url(saved_url, prepared_url):
    """Reject an internal, metadata, or cloud host, and a slot fill that changes host or userinfo.

    Path and query substitution stay allowed.
    """
    reject_cloud_url(prepared_url)
    if not isinstance(saved_url, str) or not isinstance(prepared_url, str):
        raise AppException("HTTP action host cannot be changed in callback scripts")
    saved = urlsplit(saved_url.strip())
    prepared = urlsplit(prepared_url.strip())
    saved_host = (saved.hostname or "").lower()
    prepared_host = (prepared.hostname or "").lower()
    if saved_host != prepared_host or (saved.username, saved.password) != (prepared.username, prepared.password):
        raise AppException("HTTP action host cannot be changed in callback scripts")


def _request(method, url, **kwargs):
    # Lazy import: safe_httpx imports this module for the cloud guard.
    # A script cannot opt into internal hosts by passing the host flag.
    kwargs.pop("allow_internal", None)
    kwargs.pop("_kairon_internal", None)
    kwargs.pop("domain_whitelist", None)
    kwargs.pop("_transport", None)
    from kairon.shared.pyscript.safe_httpx import request
    return request(method, url, **kwargs)


class ScriptClient:
    """httpx.Client stand-in. Every call goes through the cloud guard."""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def request(self, method, url, **kwargs):
        return _request(method, url, **kwargs)

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self.request("POST", url, **kwargs)

    def put(self, url, **kwargs):
        return self.request("PUT", url, **kwargs)

    def patch(self, url, **kwargs):
        return self.request("PATCH", url, **kwargs)

    def delete(self, url, **kwargs):
        return self.request("DELETE", url, **kwargs)

    def head(self, url, **kwargs):
        return self.request("HEAD", url, **kwargs)

    def options(self, url, **kwargs):
        return self.request("OPTIONS", url, **kwargs)


script_httpx = ModuleType("httpx")
script_httpx.request = lambda method, url, **kwargs: _request(method, url, **kwargs)
script_httpx.get = lambda url, **kwargs: _request("GET", url, **kwargs)
script_httpx.post = lambda url, **kwargs: _request("POST", url, **kwargs)
script_httpx.put = lambda url, **kwargs: _request("PUT", url, **kwargs)
script_httpx.patch = lambda url, **kwargs: _request("PATCH", url, **kwargs)
script_httpx.delete = lambda url, **kwargs: _request("DELETE", url, **kwargs)
script_httpx.head = lambda url, **kwargs: _request("HEAD", url, **kwargs)
script_httpx.options = lambda url, **kwargs: _request("OPTIONS", url, **kwargs)
script_httpx.Client = ScriptClient

# `import requests` keeps working in tenant scripts, through the same guarded client.
script_requests = ModuleType("requests")
for _name in ("request", "get", "post", "put", "patch", "delete", "head", "options"):
    setattr(script_requests, _name, getattr(script_httpx, _name))

# Exact module names a script may import. Submodules stay off the proxy.
_ALLOWED_MODULES = frozenset({
    "datetime",
    "time",
    "decimal",
    "json",
    "html",
    "bs4",
    "orjson",
    "math",
    "random",
    "string",
})

_PROXY_CACHE = {}
_NO_DEFAULT = object()


class _ScriptModule(ModuleType):
    """Public surface of an allowed module. Submodules are not attributes."""

    def __getattribute__(self, name):
        value = ModuleType.__getattribute__(self, name)
        if isinstance(value, ModuleType):
            raise AttributeError(name)
        return value


def _proxy_module(real):
    proxy = _ScriptModule(getattr(real, "__name__", "module"))
    for attr in dir(real):
        if not isinstance(attr, str) or attr.startswith("_"):
            continue
        try:
            value = getattr(real, attr)
        except Exception:
            continue
        if isinstance(value, ModuleType) or value is sys.modules:
            continue
        try:
            setattr(proxy, attr, value)
        except (AttributeError, TypeError):
            continue
    return proxy


def script_module(name):
    """Return the cached script proxy for an allowed module."""
    proxy = _PROXY_CACHE.get(name)
    if proxy is None:
        proxy = _proxy_module(importlib.import_module(name))
        _PROXY_CACHE[name] = proxy
    return proxy


def _refuse_module(value):
    if isinstance(value, ModuleType):
        raise AttributeError("module access is not allowed in callback scripts")
    return value


def script_getattr(obj, name, default=None, getattr=getattr):
    """safer_getattr that also refuses to hand a module back to the script."""
    return _refuse_module(safer_getattr(obj, name, default, getattr=getattr))


def script_builtin_getattr(obj, name, default=_NO_DEFAULT):
    if default is _NO_DEFAULT:
        value = safer_getattr(obj, name, _missing_attr)
    else:
        value = safer_getattr(obj, name, default)
    return _refuse_module(value)


def _proxy_bound_modules(mapping):
    for key, value in list(mapping.items()):
        if key in ("httpx", "requests") or value is script_httpx or value is script_requests or isinstance(value, _ScriptModule):
            continue
        if isinstance(value, ModuleType):
            mapping[key] = _proxy_module(value)


def _wrap_import(_original):
    def script_import(name, globals=None, locals=None, fromlist=(), level=0):
        if not isinstance(name, str):
            raise AppException(CLOUD_BLOCKED)
        if level != 0:
            raise Unauthorized("import of relative modules is unauthorized")
        root = name.split(".", 1)[0]
        if root in _CLOUD_MODULES:
            raise AppException(CLOUD_BLOCKED)
        if name == "httpx":
            return script_httpx
        if name == "requests":
            return script_requests
        if name not in _ALLOWED_MODULES:
            raise Unauthorized(f"import of '{name}' is unauthorized")
        return script_module(name)

    return script_import


def install_script_import_guard(script_globals):
    """Give this script the guarded HTTP client and block cloud SDK imports."""
    builtins = script_globals.get("__builtins__")
    if isinstance(builtins, dict):
        cloned = dict(builtins)
        cloned["__import__"] = _wrap_import(cloned.get("__import__"))
        cloned["getattr"] = script_builtin_getattr
        _proxy_bound_modules(cloned)
        script_globals["__builtins__"] = cloned
    script_globals.pop("requests", None)
    _proxy_bound_modules(script_globals)
    script_globals["httpx"] = script_httpx
    script_globals["requests"] = script_requests
    script_globals["_getattr_"] = script_getattr


def drop_live_requests(local_vars):
    """Drop a caller-supplied requests module so it cannot shadow the removal."""
    if not isinstance(local_vars, dict):
        return
    if "requests" in local_vars:
        local_vars["requests"] = script_requests
    if "httpx" in local_vars and local_vars["httpx"] is not script_httpx:
        local_vars["httpx"] = script_httpx

"""HTTP for callback and analytics scripts.

Address checks use safehttpx.is_public_ip. The socket is pinned with
safehttpx.SecureTransport. The library only implements GET, so other
methods use that transport. Host platform calls pass ALLOW_INTERNAL for
configured private addresses. trust_env is off: the library transport
leaves it on, and HTTP_PROXY must not point a script at metadata.
"""
import os

import httpx2
import safehttpx

from kairon.exceptions import AppException
from kairon.shared.pyscript.script_http import (
    CLOUD_BLOCKED,
    reject_cloud_url,
    reject_storage_headers,
)

# Identity check. A script-supplied True or a copied flag does not match.
ALLOW_INTERNAL = object()
DEFAULT_TIMEOUT = float(os.environ.get("SCRIPT_HTTP_TIMEOUT", 60))
MAX_RESPONSE_BYTES = int(os.environ.get("SCRIPT_MAX_RESPONSE_BYTES", 25 * 1024 * 1024))


class _Pinned(safehttpx.SecureTransport):
    """Library pin, with trust_env off and the caller's TLS settings."""

    def __init__(self, verified_ip, verify, cert):
        self.verified_ips = [verified_ip]
        self.verified_ip = verified_ip
        httpx2.HTTPTransport.__init__(self, verify=verify, cert=cert, trust_env=False)


class _GuardTransport(httpx2.BaseTransport):
    """Check every request, including each redirect hop, then send it."""

    def __init__(self, verify, cert, allow_internal):
        self._allow_internal = allow_internal
        self._verify = verify
        self._cert = cert
        self._direct = httpx2.HTTPTransport(verify=verify, cert=cert, trust_env=False)

    def handle_request(self, request):
        original = request.url
        reject_storage_headers(str(original), request.headers)
        ip = reject_cloud_url(str(original), allow_internal=self._allow_internal)
        if original.host == ip:
            return self._read(self._direct.handle_request(request))
        pinned = _Pinned(ip, self._verify, self._cert)
        try:
            # the body streams over this transport, so read it before closing
            return self._read(pinned.handle_request(request))
        finally:
            pinned.close()

    def _read(self, response):
        if self._allow_internal:  # platform calls, not script-controlled
            response.read()
            return response
        chunks, size = [], 0
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                response.close()
                raise AppException(f"HTTP response is limited to {MAX_RESPONSE_BYTES} bytes in callback scripts")
            chunks.append(chunk)
        response._content = b"".join(chunks)  # what response.read() would have stored
        return response

    def close(self):
        self._direct.close()


def request(method, url, **kwargs):
    """Same call shape as requests, on httpx2, with the safehttpx guard."""
    allow = kwargs.pop("_kairon_internal", None) is ALLOW_INTERNAL
    kwargs.pop("allow_internal", None)
    kwargs.pop("domain_whitelist", None)
    kwargs.pop("_transport", None)
    proxies = kwargs.pop("proxies", None)
    proxy = kwargs.pop("proxy", None)
    if proxies or proxy:
        raise AppException(CLOUD_BLOCKED)
    reject_cloud_url(url, allow_internal=allow)
    if "follow_redirects" not in kwargs:
        kwargs["follow_redirects"] = kwargs.pop("allow_redirects", True)
    else:
        kwargs.pop("allow_redirects", None)
    follow = kwargs.pop("follow_redirects")
    timeout = kwargs.pop("timeout", None) or DEFAULT_TIMEOUT
    verify = kwargs.pop("verify", True)
    cert = kwargs.pop("cert", None)
    params = kwargs.pop("params", None)
    if params:
        # client.request(url, params=...) replaces the URL's own query string; requests merges the two.
        url = httpx2.URL(url).copy_merge_params(params)
    with httpx2.Client(
        transport=_GuardTransport(verify, cert, allow),
        follow_redirects=follow,
        trust_env=False,
        timeout=timeout,
    ) as client:
        return client.request(method, url, **kwargs)


def get(url, **kwargs):
    return request("GET", url, **kwargs)


def post(url, **kwargs):
    return request("POST", url, **kwargs)


def put(url, **kwargs):
    return request("PUT", url, **kwargs)


def patch(url, **kwargs):
    return request("PATCH", url, **kwargs)


def delete(url, **kwargs):
    return request("DELETE", url, **kwargs)


def head(url, **kwargs):
    return request("HEAD", url, **kwargs)


def options(url, **kwargs):
    return request("OPTIONS", url, **kwargs)

import hashlib
import hmac

EVENT_AUTH_HEADER = "X-Kairon-Event-Auth"
_EVENT_TAG = b"kairon-events-v1"
# sha256 of the SECRET_KEY defaults published in this repository; anyone can sign with those.
_PUBLIC_SECRET_HASHES = frozenset({
    "36c15c0d52d73646f5359e2597290c315699fa76af6c9d2704ec7747f636dd83",
    "0eeb51fb0ed9ec750f4c7a8ff915b10027a1d8d19f4e1e9eb475b44703c7d68b",
})


def is_public_secret(secret) -> bool:
    return hashlib.sha256(str(secret).encode()).hexdigest() in _PUBLIC_SECRET_HASHES


def _hmac(secret: str, tag: bytes) -> str:
    if secret is None:
        return ""
    text = secret if isinstance(secret, str) else str(secret)
    if not text.strip() or is_public_secret(text):
        return ""
    return hmac.new(text.encode(), tag, hashlib.sha256).hexdigest()


def event_auth_token(secret: str) -> str:
    """HMAC for the event server."""
    return _hmac(secret, _EVENT_TAG)


def event_auth_token_ok(secret: str, presented: str) -> bool:
    expected = event_auth_token(secret)
    if not expected or not isinstance(presented, str) or not presented:
        return False
    # Encode first: compare_digest raises TypeError on non-ASCII str.
    return hmac.compare_digest(expected.encode(), presented.encode())


def event_auth_headers() -> dict:
    """Header trusted event callers send. Blank secret sends nothing; the server then rejects."""
    try:
        from kairon import Utility

        secret = Utility.environment["security"]["secret_key"]
    except (KeyError, TypeError):
        return {}
    token = event_auth_token(secret)
    if not token:
        return {}
    return {EVENT_AUTH_HEADER: token}


def script_request_bot(predefined_objects):
    """Bot a script run is bound to, used by the runners and the request signature.

    The top-level bot is set by the host and wins. A slot is data a script can write into a scheduled job.
    """
    objects = predefined_objects if isinstance(predefined_objects, dict) else {}
    slot = objects.get("slot") if isinstance(objects.get("slot"), dict) else {}
    return objects.get("bot") or slot.get("bot") or ""

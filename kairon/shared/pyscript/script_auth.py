import hashlib
import hmac

# Header the action server sends. A script body cannot set it.
SCRIPT_HELPER_HEADER = "X-Kairon-Script-Auth"
EVENT_AUTH_HEADER = "X-Kairon-Event-Auth"
_TAG = b"kairon-script-helpers-v1"
_EVENT_TAG = b"kairon-events-v1"
# Value shipped in git when SECRET_KEY is unset. Knowing it must not mint either HMAC.
_PUBLIC_SECRET = "b9d01861392757c66daaf1f214268e2739a5baac935071d06e2ea71a66dc5bcd"


def _hmac(secret: str, tag: bytes) -> str:
    if secret is None:
        return ""
    text = secret if isinstance(secret, str) else str(secret)
    if not text.strip() or text.strip() == _PUBLIC_SECRET:
        return ""
    return hmac.new(text.encode(), tag, hashlib.sha256).hexdigest()


def _token_ok(expected: str, presented: str) -> bool:
    if not expected or not isinstance(presented, str) or not presented:
        return False
    return hmac.compare_digest(expected, presented)


def script_helper_token(secret: str) -> str:
    """HMAC the action server must present before a script gets tenant helpers."""
    return _hmac(secret, _TAG)


def script_helper_token_ok(secret: str, presented: str) -> bool:
    return _token_ok(script_helper_token(secret), presented)


def event_auth_token(secret: str) -> str:
    """HMAC for the event server. A script-helper token must not satisfy this check."""
    return _hmac(secret, _EVENT_TAG)


def event_auth_token_ok(secret: str, presented: str) -> bool:
    return _token_ok(event_auth_token(secret), presented)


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

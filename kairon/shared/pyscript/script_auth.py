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


def script_request_bot(predefined_objects):
    """Bot a script run is bound to. Same lookup the script runners use."""
    objects = predefined_objects if isinstance(predefined_objects, dict) else {}
    slot = objects.get("slot") if isinstance(objects.get("slot"), dict) else {}
    return slot.get("bot") or objects.get("bot") or ""


def script_bearer_token(secret: str, bot: str = "", minutes: int = 5) -> str:
    """Kairon JWT for the pyscript services: signed with the platform key, bot-bound, expires in minutes.

    Empty when the key is unset or the public default, so the services then reject every caller.
    """
    if not _hmac(secret, _TAG):
        return ""
    from datetime import datetime, timedelta
    from jwt import encode
    from uuid6 import uuid7
    from kairon import Utility
    from kairon.shared.auth import Authentication
    from kairon.shared.data.constant import TOKEN_TYPE

    now = datetime.utcnow()
    claims = Authentication.encrypt_token_claims({
        "bot": bot or "", "type": TOKEN_TYPE.SCRIPT.value, "iat": now,
        "exp": now + timedelta(minutes=minutes), "jti": str(uuid7()),
    })
    return encode(claims, secret, algorithm=Utility.environment["security"]["algorithm"])


def script_bearer_ok(secret: str, authorization, bot: str = "") -> bool:
    """True for a valid, unexpired script token whose bot matches the bot the request runs for."""
    if not _hmac(secret, _TAG) or not isinstance(authorization, str) or not authorization.startswith("Bearer "):
        return False
    from jwt import decode
    from kairon import Utility
    from kairon.shared.auth import Authentication
    from kairon.shared.data.constant import TOKEN_TYPE

    try:
        decoded = decode(authorization[7:].strip(), secret,
                         algorithms=[Utility.environment["security"]["algorithm"]], options={"require": ["exp"]})
        claims = Authentication.decrypt_token_claims(decoded["sub"])
    except Exception:
        return False
    return claims.get("type") == TOKEN_TYPE.SCRIPT.value and (claims.get("bot") or "") == (bot or "")

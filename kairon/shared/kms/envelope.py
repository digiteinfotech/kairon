import base64
import binascii
import hashlib
from typing import Text

from tink import TinkError
from tink import aead as tink_aead

from kairon.shared.kms.constants import KmsErrorCategory, CURRENT_SCHEME, SCHEME_V1
from kairon.shared.kms.data_objects import KmsManager, KmsSecretItem
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.kms.provider import build_remote_aead, map_provider_error

tink_aead.register()


def key_fingerprint(provider: Text, key_identifier: Text) -> Text:
    """Short hash of the key a value was encrypted under. A label, not a lock."""
    return hashlib.sha256(f"{provider}|{key_identifier}".encode()).hexdigest()[:12]


def binding(account: int, bot: Text, llm_type: Text, field: Text) -> bytes:
    """Associated data tying a ciphertext to its account, bot and item."""
    return f"kairon-kms:{account}:{bot}:{llm_type}:{field}".encode()


def _envelope(provider: Text, key_identifier: Text, customer_identity: Text) -> tink_aead.Aead:
    remote = build_remote_aead(provider, key_identifier, customer_identity)
    return tink_aead.KmsEnvelopeAead(tink_aead.aead_key_templates.AES256_GCM, remote)


def _encrypt_v1(entry: KmsManager, llm_type: Text, field: Text, plaintext: Text) -> bytes:
    envelope = _envelope(entry.provider, entry.key_identifier, entry.customer_identity)
    return envelope.encrypt(plaintext.encode("utf-8"), binding(entry.account, entry.bot, llm_type, field))


def _decrypt_v1(entry: KmsManager, item: KmsSecretItem, ciphertext: bytes) -> Text:
    envelope = _envelope(entry.provider, entry.key_identifier, entry.customer_identity)
    return envelope.decrypt(ciphertext, binding(entry.account, entry.bot, item.llm_type, item.field)).decode("utf-8")


# The reader picks the decrypt behavior from the item's own scheme alone.
_DECRYPTORS = {SCHEME_V1: _decrypt_v1}


def encrypt_item(entry: KmsManager, llm_type: Text, field: Text, plaintext: Text) -> KmsSecretItem:
    """
    Envelope-encrypt a value under the entry's customer-owned key, in the current format.
    Every call generates a fresh data key, so equal plaintexts give different ciphertexts.
    """
    try:
        ciphertext = _encrypt_v1(entry, llm_type, field, plaintext)
    except CustomerKeyError:
        raise
    except TinkError:
        raise CustomerKeyError(KmsErrorCategory.integrity_failure) from None
    except Exception as exc:
        raise CustomerKeyError(map_provider_error(exc)) from None
    return KmsSecretItem(
        llm_type=llm_type,
        field=field,
        ciphertext=base64.urlsafe_b64encode(ciphertext).decode(),
        scheme=CURRENT_SCHEME,
        key_fingerprint=key_fingerprint(entry.provider, entry.key_identifier),
    )


def decrypt_item(entry: KmsManager, item: KmsSecretItem) -> Text:
    """Decrypt one item through the customer's KMS. The plaintext goes only to the caller."""
    decryptor = _DECRYPTORS.get(item.scheme)
    if decryptor is None:
        raise CustomerKeyError(KmsErrorCategory.integrity_failure)
    if item.key_fingerprint != key_fingerprint(entry.provider, entry.key_identifier):
        raise CustomerKeyError(KmsErrorCategory.configuration_mismatch)
    try:
        ciphertext = base64.urlsafe_b64decode(item.ciphertext.encode())
        return decryptor(entry, item, ciphertext)
    except CustomerKeyError:
        raise
    except (TinkError, binascii.Error, ValueError, UnicodeDecodeError):
        raise CustomerKeyError(KmsErrorCategory.integrity_failure) from None
    except Exception as exc:
        raise CustomerKeyError(map_provider_error(exc)) from None

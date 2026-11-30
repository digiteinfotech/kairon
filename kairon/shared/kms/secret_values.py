import base64
import binascii
import hashlib
from typing import Text, Optional, Tuple

from kairon.shared.kms import envelope
from kairon.shared.kms.constants import KmsErrorCategory, KmsConfigState
from kairon.shared.kms.data_objects import CustomerKmsConfig
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.kms.processor import CustomerKmsProcessor
from kairon.shared.utils import Utility

PREFIX = "ckms1"
_SEPARATOR = "$"


def is_customer_key_value(value: Optional[Text]) -> bool:
    """The scheme is read from the stored value alone: legacy values never carry this marker."""
    return isinstance(value, str) and value.startswith(PREFIX + _SEPARATOR)


def key_fingerprint(config: CustomerKmsConfig) -> Text:
    return hashlib.sha256(f"{config.provider}|{config.key_identifier}".encode()).hexdigest()[:12]


def seal(config: CustomerKmsConfig, plaintext: Text) -> Text:
    """Encrypt under the customer's key and record the scheme and the configuration used."""
    ciphertext = envelope.encrypt_secret(config, plaintext)
    return _SEPARATOR.join(
        [PREFIX, str(config.id), key_fingerprint(config), base64.urlsafe_b64encode(ciphertext).decode()]
    )


def parse(value: Text) -> Tuple[Text, Text, bytes]:
    """Return (configuration id, key fingerprint, ciphertext); a malformed value is an integrity failure."""
    parts = value.split(_SEPARATOR)
    if len(parts) != 4 or parts[0] != PREFIX:
        raise CustomerKeyError(KmsErrorCategory.integrity_failure)
    try:
        return parts[1], parts[2], base64.urlsafe_b64decode(parts[3].encode())
    except (binascii.Error, ValueError):
        raise CustomerKeyError(KmsErrorCategory.integrity_failure) from None


def unseal(config: Optional[CustomerKmsConfig], value: Text) -> Text:
    """
    Decrypt a customer-key value with the account's configuration. A value written under a
    configuration that no longer exists, or under a different key, is a configuration mismatch.
    """
    config_id, fingerprint, ciphertext = parse(value)
    if config is None or str(config.id) != config_id or key_fingerprint(config) != fingerprint:
        raise CustomerKeyError(KmsErrorCategory.configuration_mismatch)
    return envelope.decrypt_secret(config, ciphertext)


def read(account: int, value: Text) -> Text:
    """
    Read a stored secret. The scheme comes from the value itself: legacy values are decrypted
    with the legacy key and never reach a KMS; customer-key values go through the account's key.
    """
    if is_customer_key_value(value):
        return unseal(CustomerKmsProcessor.get_config(account), value)
    return Utility.decrypt_message(value)


def write(account: int, plaintext: Text) -> Text:
    """
    Store a secret. The scheme follows the account's key configuration: customer key while it
    is active; legacy while draining or when the account has no configuration (no KMS call).
    """
    config = CustomerKmsProcessor.get_config(account)
    if config is not None and config.state == KmsConfigState.active.value:
        return seal(config, plaintext)
    return Utility.encrypt_message(plaintext)


def encrypt_on_save(document, field: Text, account: int):
    """
    Body of a store's pre-save hook. Encrypts the field only when it is new or was set by the
    caller, using the scheme that follows the account's key configuration. A save that does not
    touch the field leaves the stored value, legacy or customer-key, exactly as it was.
    If the customer's KMS fails, this raises and the save does not happen: nothing is written
    in the legacy scheme as a fallback.
    """
    value = getattr(document, field, None)
    if Utility.check_empty_string(value):
        return
    if document._created or field in document._get_changed_fields():
        setattr(document, field, write(account, value))


def encrypt_keys_on_save(document, dict_field: Text, keys, account: int):
    """
    Like `encrypt_on_save`, for secrets held as keys of a dict field. Encrypts only when the
    document is new or the dict was set or changed by the caller.
    """
    values = getattr(document, dict_field, None) or {}
    changed = document._created or any(
        f == dict_field or f.startswith(dict_field + ".") for f in document._get_changed_fields()
    )
    if not changed:
        return
    for key in keys:
        if not Utility.check_empty_string(values.get(key)):
            values[key] = write(account, values[key])
    setattr(document, dict_field, values)

from typing import Text

from tink import TinkError
from tink import aead as tink_aead

from kairon.shared.kms.constants import KmsErrorCategory
from kairon.shared.kms.data_objects import CustomerKmsConfig
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.kms.provider import build_remote_aead, map_provider_error

tink_aead.register()


def account_binding(account: int) -> bytes:
    """Associated data that ties a ciphertext to the account it was written for."""
    return f"kairon-account:{account}".encode()


def _envelope(config: CustomerKmsConfig) -> tink_aead.Aead:
    remote = build_remote_aead(config.provider, config.key_identifier, config.customer_identity)
    return tink_aead.KmsEnvelopeAead(tink_aead.aead_key_templates.AES256_GCM, remote)


def encrypt_secret(config: CustomerKmsConfig, plaintext: Text) -> bytes:
    """
    Envelope-encrypt under the customer's key: a fresh data key encrypts the value, and
    only the customer's KMS can unwrap that data key. Nothing readable is returned.
    """
    try:
        return _envelope(config).encrypt(plaintext.encode("utf-8"), account_binding(config.account))
    except CustomerKeyError:
        raise
    except TinkError:
        raise CustomerKeyError(KmsErrorCategory.integrity_failure) from None
    except Exception as exc:
        raise CustomerKeyError(map_provider_error(exc)) from None


def decrypt_secret(config: CustomerKmsConfig, ciphertext: bytes) -> Text:
    """Decrypt through the customer's KMS. The plaintext is returned to the caller only."""
    try:
        return _envelope(config).decrypt(ciphertext, account_binding(config.account)).decode("utf-8")
    except CustomerKeyError:
        raise
    except (TinkError, UnicodeDecodeError):
        raise CustomerKeyError(KmsErrorCategory.integrity_failure) from None
    except Exception as exc:
        raise CustomerKeyError(map_provider_error(exc)) from None

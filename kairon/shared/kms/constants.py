from enum import Enum


class KmsProvider(str, Enum):
    gcp = "gcp"
    aws = "aws"


class KmsEntryStatus(str, Enum):
    """A removed entry stays only as a marker with no items and no ciphertext."""

    active = "active"
    deleted = "deleted"


class SecretField(str, Enum):
    api_key = "api_key"
    token = "token"


# Format versions of an item's ciphertext. New or replaced items use CURRENT_SCHEME.
SCHEME_V1 = "envelope-aes256gcm-v1"
CURRENT_SCHEME = SCHEME_V1


class KmsErrorCategory(str, Enum):
    """The single list of error categories shared by every customer-owned KMS key kit."""

    access_denied = "access denied"
    key_not_found = "key not found"
    key_disabled_or_deleted = "key disabled or deleted"
    provider_unreachable = "provider unreachable"
    configuration_mismatch = "configuration mismatch"
    integrity_failure = "integrity failure"

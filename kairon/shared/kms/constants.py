from enum import Enum


class KmsProvider(str, Enum):
    gcp = "gcp"
    aws = "aws"


class KmsConfigState(str, Enum):
    """A configuration record exists only while active or draining; removed means no record."""

    active = "active"
    draining = "draining"


class KmsErrorCategory(str, Enum):
    """The single list of error categories shared by every customer-owned KMS key kit."""

    access_denied = "access denied"
    key_not_found = "key not found"
    key_disabled_or_deleted = "key disabled or deleted"
    provider_unreachable = "provider unreachable"
    configuration_mismatch = "configuration mismatch"
    integrity_failure = "integrity failure"

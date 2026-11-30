import re
from dataclasses import dataclass
from typing import Dict, Iterator, List

from kairon.shared.kms.data_objects import CustomerKmsConfig
from kairon.shared.kms.secret_values import PREFIX

LLM_SECRET = "llm_secret"
IDP_CREDENTIAL = "idp_credential"

_ANY_CUSTOMER_KEY = re.compile(f"^{re.escape(PREFIX)}\\$")


@dataclass(frozen=True)
class StoredValue:
    """Where a covered secret value lives. Holds the stored (still encrypted) value only."""

    secret_type: str
    collection: object
    doc_id: object
    field: str
    value: str


def _config_pattern(config_id: str) -> re.Pattern:
    return re.compile(f"^{re.escape(PREFIX)}\\${re.escape(config_id)}\\$")


def _stores(account: int) -> List[tuple]:
    """
    Every covered store as (type, collection, base filter, fields), one place for all callers.
    LLM secrets without a bot are account-level and belong to the account of the saving user.
    """
    from kairon.idp.data_objects import IdpConfig
    from kairon.shared.account.data_objects import User
    from kairon.shared.admin.data_objects import LLMSecret

    emails = [u.email for u in User.objects(account=account)]
    return [
        (
            LLM_SECRET,
            LLMSecret._get_collection(),
            {"user": {"$in": emails}, "$or": [{"bot": None}, {"bot": ""}]},
            ["api_key", "token"],
        ),
        (
            IDP_CREDENTIAL,
            IdpConfig._get_collection(),
            {"account": account},
            ["config.client_id", "config.client_secret"],
        ),
    ]


def count_by_type(config: CustomerKmsConfig) -> Dict[str, int]:
    """Customer-key values stored under this configuration, per covered type. Never reads values."""
    pattern = _config_pattern(str(config.id))
    counts = {}
    for secret_type, collection, base, fields in _stores(config.account):
        counts[secret_type] = sum(collection.count_documents({**base, f: pattern}) for f in fields)
    return counts


def count_dependents(config: CustomerKmsConfig) -> int:
    return sum(count_by_type(config).values())


def count_legacy_by_type(account: int) -> Dict[str, int]:
    """Legacy-scheme values still stored for the account, per covered type. Never reads values."""
    counts = {}
    for secret_type, collection, base, fields in _stores(account):
        counts[secret_type] = sum(
            collection.count_documents({**base, f: {"$not": _ANY_CUSTOMER_KEY, "$nin": [None, ""]}})
            for f in fields
        )
    return counts


def iter_customer_key_values(config: CustomerKmsConfig) -> Iterator[StoredValue]:
    """Customer-key values stored under this configuration."""
    pattern = _config_pattern(str(config.id))
    for secret_type, collection, base, fields in _stores(config.account):
        for field in fields:
            for doc in collection.find({**base, field: pattern}, {field: 1}):
                node = doc
                for part in field.split("."):
                    node = node[part]
                yield StoredValue(secret_type, collection, doc["_id"], field, node)

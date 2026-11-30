import re
from typing import Dict

from kairon.shared.kms.data_objects import CustomerKmsConfig
from kairon.shared.kms.secret_values import PREFIX

LLM_SECRET = "llm_secret"
IDP_CREDENTIAL = "idp_credential"


def _pattern(config_id: str) -> str:
    return f"^{re.escape(PREFIX)}\\${re.escape(config_id)}\\$"


def count_by_type(config: CustomerKmsConfig) -> Dict[str, int]:
    """
    Number of customer-key values stored under this configuration, per covered secret type.
    Counts values (an LLM key and token are two), never reads or returns them.
    """
    from kairon.idp.data_objects import IdpConfig
    from kairon.shared.account.data_objects import User
    from kairon.shared.admin.data_objects import LLMSecret

    pattern = {"$regex": _pattern(str(config.id))}
    emails = [u.email for u in User.objects(account=config.account)]
    # an LLM secret without a bot is account-level; its account is the account of the saving user
    account_level = {"user": {"$in": emails}, "$or": [{"bot": None}, {"bot": ""}]}
    llm = LLMSecret._get_collection()
    llm_count = llm.count_documents({**account_level, "api_key": pattern}) + llm.count_documents(
        {**account_level, "token": pattern}
    )
    idp = IdpConfig._get_collection()
    idp_base = {"account": config.account}
    idp_count = idp.count_documents({**idp_base, "config.client_id": pattern}) + idp.count_documents(
        {**idp_base, "config.client_secret": pattern}
    )
    return {LLM_SECRET: llm_count, IDP_CREDENTIAL: idp_count}


def count_dependents(config: CustomerKmsConfig) -> int:
    return sum(count_by_type(config).values())

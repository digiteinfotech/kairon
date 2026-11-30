import os
import re
from typing import Text

from mongoengine import NotUniqueError, DoesNotExist

from kairon.exceptions import AppException
from kairon.shared.account.data_objects import Account, Bot
from kairon.shared.kms.constants import KmsProvider, KmsErrorCategory, KmsConfigState
from kairon.shared.kms.data_objects import CustomerKmsConfig
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.kms.provider import build_remote_aead
from kairon.shared.utils import Utility

_GCP_KEY = re.compile(r"^projects/[^/\s]+/locations/[^/\s]+/keyRings/[^/\s]+/cryptoKeys/[^/\s]+$")
_AWS_KEY = re.compile(
    r"^arn:aws(?:-[a-z]+)*:kms:[a-z0-9-]+:\d{12}:"
    r"(?:key/(?:mrk-[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})|alias/[\w/_-]+)$"
)
_KEY_FORMATS = {KmsProvider.gcp.value: _GCP_KEY, KmsProvider.aws.value: _AWS_KEY}


class CustomerKmsProcessor:
    """Account-level configuration of the customer-owned KMS key."""

    @staticmethod
    def validate_provider_and_key(provider: Text, key_identifier: Text):
        """Only GCP Cloud KMS and AWS KMS; the key identifier must match the provider's format."""
        if provider not in _KEY_FORMATS:
            raise AppException(
                f"Unsupported provider. Supported providers: {', '.join(sorted(_KEY_FORMATS))}"
            )
        if not key_identifier or not _KEY_FORMATS[provider].match(key_identifier):
            raise AppException(f"Key identifier does not match the {provider} key format")

    @staticmethod
    def kairon_identities() -> dict:
        """The Kairon identities the customer must authorize on the key, per provider."""
        cfg = Utility.environment.get("customer_kms") or {}
        return {
            KmsProvider.gcp.value: cfg.get("kairon_gcp_service_account") or None,
            KmsProvider.aws.value: cfg.get("kairon_aws_principal") or None,
        }

    @staticmethod
    def view_config(account: int):
        """The stored configuration plus the Kairon identity to authorize; never any credential."""
        identities = CustomerKmsProcessor.kairon_identities()
        config = CustomerKmsProcessor.get_config(account)
        if config is None:
            return {"configured": False, "kairon_identities": identities}
        return {
            "configured": True,
            "provider": config.provider,
            "key_identifier": config.key_identifier,
            "customer_identity": config.customer_identity,
            "state": config.state,
            "kairon_identity": identities[config.provider],
        }

    @staticmethod
    def check_key_access(provider: Text, key_identifier: Text, customer_identity: Text):
        """
        Encrypt then decrypt a random test value through the customer's key.
        The test value lives only in memory; a failure raises one shared-category error.
        """
        aead = build_remote_aead(provider, key_identifier, customer_identity)
        probe = os.urandom(16)
        if aead.decrypt(aead.encrypt(probe, b""), b"") != probe:
            raise CustomerKeyError(KmsErrorCategory.integrity_failure)

    @staticmethod
    def assert_account_admin(account: int, user: Text):
        """The account admin is the account owner; no other account-level role exists."""
        if not Account.objects(id=account, user=user, status=True).first():
            raise AppException("Only an admin of the account can manage its key configuration")

    @staticmethod
    def get_config(account: int):
        """Active or draining configuration of the account, or None."""
        return CustomerKmsConfig.objects(account=account).first()

    @staticmethod
    def get_config_for_bot(bot: Text):
        """A bot never has its own configuration: it resolves to the configuration of its account."""
        try:
            account = Bot.objects().get(id=bot).account
        except DoesNotExist:
            raise AppException("Bot does not exist")
        return CustomerKmsProcessor.get_config(account)

    @staticmethod
    def create_config(
        account: int, user: Text, provider: Text, key_identifier: Text, customer_identity: Text
    ):
        CustomerKmsProcessor.assert_account_admin(account, user)
        CustomerKmsProcessor.validate_provider_and_key(provider, key_identifier)
        if not customer_identity or not customer_identity.strip():
            raise AppException("Customer identity is required")
        CustomerKmsProcessor.check_key_access(provider, key_identifier, customer_identity.strip())
        config = CustomerKmsConfig(
            account=account,
            provider=provider,
            key_identifier=key_identifier,
            customer_identity=customer_identity.strip(),
            user=user,
        )
        try:
            config.save()
        except NotUniqueError:
            raise AppException("A key configuration already exists for this account")
        return config

    @staticmethod
    def change_config(
        account: int,
        user: Text,
        provider: Text = None,
        key_identifier: Text = None,
        customer_identity: Text = None,
    ):
        CustomerKmsProcessor.assert_account_admin(account, user)
        config = CustomerKmsProcessor.get_config(account)
        if config is None:
            raise AppException("No key configuration exists for this account")
        new_provider = provider or config.provider
        new_key = key_identifier or config.key_identifier
        new_identity = customer_identity.strip() if customer_identity else config.customer_identity
        CustomerKmsProcessor.validate_provider_and_key(new_provider, new_key)
        if new_provider != config.provider or new_key != config.key_identifier:
            dependents = CustomerKmsProcessor.count_dependents(config)
            if dependents:
                raise AppException(
                    f"Provider and key identifier cannot change while {dependents} secret(s) "
                    "are encrypted under this key"
                )
        CustomerKmsProcessor.check_key_access(new_provider, new_key, new_identity)
        config.provider = new_provider
        config.key_identifier = new_key
        config.customer_identity = new_identity
        config.user = user
        config.save()
        return config

    @staticmethod
    def count_dependents(config: CustomerKmsConfig) -> int:
        from kairon.shared.kms import dependents

        return dependents.count_dependents(config)

    @staticmethod
    def remove_config(account: int, user: Text) -> dict:
        """
        Start removal. With no dependent secrets the configuration is removed at once; with
        dependents it enters draining (reads still work, writes go to legacy) until the count is zero.
        """
        CustomerKmsProcessor.assert_account_admin(account, user)
        config = CustomerKmsProcessor.get_config(account)
        if config is None:
            raise AppException("No key configuration exists for this account")
        dependents = CustomerKmsProcessor.count_dependents(config)
        if dependents == 0:
            config.delete(user=user)
            return {"state": "removed", "dependent_secrets": 0}
        if config.state != KmsConfigState.draining.value:
            config.state = KmsConfigState.draining.value
            config.user = user
            config.save()
        return {"state": KmsConfigState.draining.value, "dependent_secrets": dependents}

    @staticmethod
    def finish_removal_if_drained(account: int) -> bool:
        """Complete removal once a draining configuration has no dependent secrets left."""
        config = CustomerKmsProcessor.get_config(account)
        if (
            config is None
            or config.state != KmsConfigState.draining.value
            or CustomerKmsProcessor.count_dependents(config)
        ):
            return False
        config.delete(user="system")
        return True

    @staticmethod
    def cancel_removal(account: int, user: Text):
        """Return a draining configuration to active; the next covered write uses the customer key."""
        CustomerKmsProcessor.assert_account_admin(account, user)
        config = CustomerKmsProcessor.get_config(account)
        if config is None:
            raise AppException("No key configuration exists for this account")
        if config.state != KmsConfigState.draining.value:
            raise AppException("Key configuration is not draining")
        config.state = KmsConfigState.active.value
        config.user = user
        config.save()
        return config

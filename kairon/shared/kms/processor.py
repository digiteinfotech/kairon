import os
import re
from datetime import datetime
from typing import Text

from mongoengine import NotUniqueError, DoesNotExist

from kairon.exceptions import AppException
from kairon.shared.constants import ADMIN_ACCESS
from kairon.shared.data.audit.processor import AuditDataProcessor
from kairon.shared.data.constant import AuditlogActions
from kairon.shared.kms import envelope
from kairon.shared.kms.constants import (
    KmsProvider,
    KmsEntryStatus,
    SecretField,
    KmsErrorCategory,
)
from kairon.shared.kms.data_objects import KmsManager
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.kms.provider import build_remote_aead
from kairon.shared.utils import Utility

ENTITY = "KmsManager"

_GCP_KEY = re.compile(r"^projects/[^/\s]+/locations/[^/\s]+/keyRings/[^/\s]+/cryptoKeys/[^/\s]+$")
_AWS_KEY = re.compile(
    r"^arn:aws(?:-[a-z]+)*:kms:[a-z0-9-]+:\d{12}:"
    r"(?:key/(?:mrk-[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})|alias/[\w/_-]+)$"
)
_KEY_FORMATS = {KmsProvider.gcp.value: _GCP_KEY, KmsProvider.aws.value: _AWS_KEY}


class KmsManagerProcessor:
    """
    Per-bot KMS manager entry: the key setup and the bot's LLM secrets encrypted under the
    customer's own KMS key. Validation errors are plain AppExceptions; failures of the key or
    KMS path are CustomerKeyError with exactly one category.
    """

    # ---------------------------------------------------------------- access
    @staticmethod
    def assert_bot_admin(bot: Text, user: Text):
        """Bot admin = owner or admin role on the bot."""
        from kairon.shared.account.processor import AccountProcessor

        try:
            role = AccountProcessor.fetch_role_for_user(user, bot)["role"]
        except AppException:
            role = None
        if role not in ADMIN_ACCESS:
            raise AppException("Only a bot admin can manage the KMS manager entry")

    @staticmethod
    def _account_of(bot: Text) -> int:
        from kairon.shared.account.processor import AccountProcessor

        try:
            return AccountProcessor.get_bot(bot)["account"]
        except DoesNotExist:
            raise AppException("Bot does not exist")

    @staticmethod
    def get_entry(bot: Text):
        """The bot's active entry, or None (no entry, or only a deleted marker)."""
        return KmsManager.objects(bot=bot, status=KmsEntryStatus.active.value).first()

    @staticmethod
    def _require_entry(bot: Text) -> KmsManager:
        entry = KmsManagerProcessor.get_entry(bot)
        if entry is None:
            raise AppException("No key setup exists for this bot")
        return entry

    # ----------------------------------------------------------------- audit
    @staticmethod
    def _audit(bot: Text, account: int, user: Text, action: AuditlogActions, what: Text, **item):
        """One audit entry. The data never carries a value or a ciphertext."""
        data = {"event": what, "bot": bot, "account": account, **item}
        AuditDataProcessor.log(ENTITY, account=account, bot=bot, email=user, data=data, action=action.value)

    # ----------------------------------------------------------- validations
    @staticmethod
    def validate_provider_and_key(provider: Text, key_identifier: Text):
        if provider not in _KEY_FORMATS:
            raise AppException(
                f"Unsupported provider. Supported providers: {', '.join(sorted(_KEY_FORMATS))}"
            )
        if not key_identifier or not _KEY_FORMATS[provider].match(key_identifier):
            raise AppException(f"Key identifier does not match the {provider} key format")

    @staticmethod
    def kairon_identities() -> dict:
        """Kairon identities the customer must authorize on the key, per provider."""
        cfg = Utility.environment.get("customer_kms") or {}
        return {
            KmsProvider.gcp.value: cfg.get("kairon_gcp_service_account") or None,
            KmsProvider.aws.value: cfg.get("kairon_aws_principal") or None,
        }

    @staticmethod
    def check_key_access(provider: Text, key_identifier: Text, customer_identity: Text):
        """
        Encrypt then decrypt a fresh random test value through the key. The value lives only in
        memory. A failure raises a CustomerKeyError with exactly one category.
        """
        aead = build_remote_aead(provider, key_identifier, customer_identity)
        probe = os.urandom(16)
        if aead.decrypt(aead.encrypt(probe, b""), b"") != probe:
            raise CustomerKeyError(KmsErrorCategory.integrity_failure)

    # ----------------------------------------------------------------- setup
    @staticmethod
    def create_entry(bot: Text, user: Text, provider: Text, key_identifier: Text, customer_identity: Text):
        if not bot or not str(bot).strip():
            raise AppException("Bot is required")
        KmsManagerProcessor.assert_bot_admin(bot, user)
        account = KmsManagerProcessor._account_of(bot)
        KmsManagerProcessor.validate_provider_and_key(provider, key_identifier)
        if not customer_identity or not customer_identity.strip():
            raise AppException("Customer identity is required")
        customer_identity = customer_identity.strip()
        KmsManagerProcessor.check_key_access(provider, key_identifier, customer_identity)
        now = datetime.utcnow()
        entry = KmsManager(
            bot=bot, account=account, provider=provider, key_identifier=key_identifier,
            customer_identity=customer_identity, secrets=[], user=user, timestamp=now, updated_on=now,
        )
        try:
            entry.save(force_insert=True)
        except NotUniqueError:
            # only a deleted marker may be reactivated, atomically, so concurrent creates give one entry
            entry = KmsManager.objects(bot=bot, status=KmsEntryStatus.deleted.value).modify(
                new=True,
                set__status=KmsEntryStatus.active.value, set__account=account, set__provider=provider,
                set__key_identifier=key_identifier, set__customer_identity=customer_identity,
                set__secrets=[], set__user=user, set__timestamp=now, set__updated_on=now,
            )
            if entry is None:
                raise AppException("A KMS manager entry already exists for this bot")
        KmsManagerProcessor._audit(bot, account, user, AuditlogActions.SAVE, "entry_created")
        return entry

    @staticmethod
    def change_setup(bot: Text, user: Text, provider: Text = None, key_identifier: Text = None,
                     customer_identity: Text = None):
        KmsManagerProcessor.assert_bot_admin(bot, user)
        entry = KmsManagerProcessor._require_entry(bot)
        new_provider = provider or entry.provider
        new_key = key_identifier or entry.key_identifier
        new_identity = customer_identity.strip() if customer_identity else entry.customer_identity
        KmsManagerProcessor.validate_provider_and_key(new_provider, new_key)
        if (new_provider != entry.provider or new_key != entry.key_identifier) and entry.secrets:
            raise AppException(
                f"Provider and key identifier cannot change while {len(entry.secrets)} secret item(s) exist"
            )
        KmsManagerProcessor.check_key_access(new_provider, new_key, new_identity)
        entry.provider, entry.key_identifier, entry.customer_identity = new_provider, new_key, new_identity
        entry.user, entry.updated_on = user, datetime.utcnow()
        entry.save()
        KmsManagerProcessor._audit(bot, entry.account, user, AuditlogActions.UPDATE, "entry_changed")
        return entry

    @staticmethod
    def remove_entry(bot: Text, user: Text):
        """Erase every item and ciphertext. Only a deleted marker with no items may remain."""
        KmsManagerProcessor.assert_bot_admin(bot, user)
        entry = KmsManagerProcessor._require_entry(bot)
        KmsManager._get_collection().update_one(
            {"bot": bot},
            {"$set": {"secrets": [], "status": KmsEntryStatus.deleted.value, "user": user,
                      "updated_on": datetime.utcnow()}},
        )
        KmsManagerProcessor._audit(bot, entry.account, user, AuditlogActions.DELETE, "entry_removed")

    # ----------------------------------------------------------------- items
    @staticmethod
    def _validate_item_key(llm_type: Text, field: Text):
        if not llm_type or not str(llm_type).strip():
            raise AppException("LLM type is required")
        if field not in [f.value for f in SecretField]:
            raise AppException(f"Field must be one of: {', '.join(f.value for f in SecretField)}")

    @staticmethod
    def put_item(bot: Text, user: Text, llm_type: Text, field: Text, value: Text):
        """Add or replace the item for (llm_type, field). A failure writes nothing."""
        KmsManagerProcessor.assert_bot_admin(bot, user)
        KmsManagerProcessor._validate_item_key(llm_type, field)
        if Utility.check_empty_string(value):
            raise AppException("Secret value is required")
        entry = KmsManagerProcessor._require_entry(bot)
        item = envelope.encrypt_item(entry, llm_type, field, value)  # KMS failure raises before any write
        pair = {"llm_type": llm_type, "field": field}
        now = datetime.utcnow()
        collection = KmsManager._get_collection()
        document = item.to_mongo().to_dict()
        base = {"bot": bot, "status": KmsEntryStatus.active.value}
        # replace in place, or push only when the pair is absent, so a pair never has two items
        replaced = collection.update_one(
            {**base, "secrets": {"$elemMatch": pair}},
            {"$set": {"secrets.$": document, "user": user, "updated_on": now}},
        ).matched_count
        action, what = AuditlogActions.UPDATE, "item_replaced"
        if not replaced:
            pushed = collection.update_one(
                {**base, "secrets": {"$not": {"$elemMatch": pair}}},
                {"$push": {"secrets": document}, "$set": {"user": user, "updated_on": now}},
            ).matched_count
            if not pushed:
                raise AppException("The KMS manager entry changed during the save; nothing was stored")
            action, what = AuditlogActions.SAVE, "item_added"
        KmsManagerProcessor._audit(bot, entry.account, user, action, what, llm_type=llm_type, field=field)

    @staticmethod
    def delete_item(bot: Text, user: Text, llm_type: Text, field: Text):
        KmsManagerProcessor.assert_bot_admin(bot, user)
        KmsManagerProcessor._validate_item_key(llm_type, field)
        entry = KmsManagerProcessor._require_entry(bot)
        pair = {"llm_type": llm_type, "field": field}
        removed = KmsManager._get_collection().update_one(
            {"bot": bot, "status": KmsEntryStatus.active.value, "secrets": {"$elemMatch": pair}},
            {"$pull": {"secrets": pair}, "$set": {"user": user, "updated_on": datetime.utcnow()}},
        )
        if not removed.matched_count:
            raise AppException("Secret item not found")
        KmsManagerProcessor._audit(
            bot, entry.account, user, AuditlogActions.DELETE, "item_deleted", llm_type=llm_type, field=field
        )

    # ------------------------------------------------------------------ view
    @staticmethod
    def view_entry(bot: Text, user: Text) -> dict:
        """Key setup plus item identity and timestamps. Never a ciphertext or a plaintext."""
        KmsManagerProcessor.assert_bot_admin(bot, user)
        identities = KmsManagerProcessor.kairon_identities()
        entry = KmsManagerProcessor.get_entry(bot)
        if entry is None:
            return {"configured": False, "kairon_identities": identities}
        return {
            "configured": True,
            "bot": entry.bot,
            "account": entry.account,
            "provider": entry.provider,
            "key_identifier": entry.key_identifier,
            "customer_identity": entry.customer_identity,
            "kairon_identity": identities[entry.provider],
            "status": entry.status,
            "secrets": [
                {"llm_type": i.llm_type, "field": i.field, "updated_on": i.updated_on} for i in entry.secrets
            ],
            "timestamp": entry.timestamp,
            "updated_on": entry.updated_on,
        }

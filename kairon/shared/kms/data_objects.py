from datetime import datetime

from mongoengine import (
    Document,
    EmbeddedDocument,
    EmbeddedDocumentListField,
    LongField,
    StringField,
    DateTimeField,
)

from kairon.shared.kms.constants import KmsProvider, KmsEntryStatus, SecretField


class KmsSecretItem(EmbeddedDocument):
    """
    One encrypted LLM secret value of a bot. Identified inside its entry by (llm_type, field).
    `ciphertext` is the only place the ciphertext lives; scheme and key fingerprint are per item
    so items written in different format versions, or under a different key, can be told apart.
    """

    llm_type = StringField(required=True)
    field = StringField(required=True, choices=[f.value for f in SecretField])
    ciphertext = StringField(required=True)
    scheme = StringField(required=True)
    key_fingerprint = StringField(required=True)
    updated_on = DateTimeField(default=datetime.utcnow)


class KmsManager(Document):
    """
    Per-bot entry: the key setup and the bot's encrypted LLM secrets.

    Plain Document on purpose: entry and item changes are audited explicitly with data that
    never includes ciphertext. There is deliberately no field for any customer credential.
    """

    bot = StringField(required=True)
    account = LongField(required=True)
    provider = StringField(required=True, choices=[p.value for p in KmsProvider])
    key_identifier = StringField(required=True)
    customer_identity = StringField(required=True)
    secrets = EmbeddedDocumentListField(KmsSecretItem)
    user = StringField(required=True)
    status = StringField(default=KmsEntryStatus.active.value, choices=[s.value for s in KmsEntryStatus])
    timestamp = DateTimeField(default=datetime.utcnow)
    updated_on = DateTimeField(default=datetime.utcnow)

    meta = {
        "collection": "kmsmanager",
        "indexes": [{"fields": ["bot"], "unique": True}, {"fields": ["account"]}],
    }

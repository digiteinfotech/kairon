from datetime import datetime

from mongoengine import LongField, StringField, DateTimeField

from kairon.shared.data.audit.data_objects import Auditlog
from kairon.shared.data.signals import auditlogger
from kairon.shared.kms.constants import KmsProvider, KmsConfigState


@auditlogger.log
class CustomerKmsConfig(Auditlog):
    """
    Account-level customer-owned KMS key configuration.

    Deliberately has no field for any customer credential: access is granted by the
    customer to a Kairon identity. One record per account (unique index); a removed
    configuration has no record.
    """

    account = LongField(required=True)
    provider = StringField(required=True, choices=[p.value for p in KmsProvider])
    key_identifier = StringField(required=True)
    customer_identity = StringField(required=True)
    state = StringField(
        default=KmsConfigState.active.value,
        choices=[s.value for s in KmsConfigState],
    )
    user = StringField(required=True)
    timestamp = DateTimeField(default=datetime.utcnow)

    meta = {"indexes": [{"fields": ["account"], "unique": True}]}

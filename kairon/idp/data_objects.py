from datetime import datetime

from mongoengine import (
    signals,
    StringField,
    BooleanField,
    ListField, DateTimeField, DictField
)

from kairon.idp.constants import IDPConfigType
from kairon.shared.data.audit.data_objects import Auditlog
from kairon.shared.data.signals import auditlogger
from kairon.shared.kms import secret_values
from kairon.shared.utils import Utility


@auditlogger.log
class IdpConfig(Auditlog):
    user = StringField(required=True)
    account = ListField(required=True)
    organization = StringField(required=True)
    status = BooleanField(default=True)
    timestamp = DateTimeField(default=datetime.utcnow)
    config_type = StringField()
    config_sub_type = StringField(choices=[config_type.value for config_type in IDPConfigType])
    realm_name = StringField()
    idp_client_id = StringField()
    idp_client_secret = StringField()
    idp_admin_client_secret = StringField()
    config = DictField()

    meta = {"indexes": [{"fields": ["account", ("account", "realm_name", "status")]}]}

    @classmethod
    def pre_save_post_validation(cls, sender, document, **kwargs):
        # The owning account is the first one listed. The client credentials follow that account's
        # key configuration: customer key while it is active, the legacy scheme otherwise.
        secret_values.encrypt_keys_on_save(document, "config", ("client_id", "client_secret"), document.account[0])


signals.pre_save_post_validation.connect(IdpConfig.pre_save_post_validation, sender=IdpConfig)

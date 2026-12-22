from datetime import datetime

from mongoengine import StringField, DateTimeField, DynamicDocument, DictField

from kairon.shared.data.constant import EVENT_STATUS
from kairon.shared.data.audit.data_objects import Auditlog
from kairon.shared.data.signals import push_notification, auditlogger


@auditlogger.log
@push_notification.apply
class CatalogSyncLogs(DynamicDocument):
    execution_id = StringField(required=True, unique=True)
    raw_payload = DictField(required=True)
    processed_payload = DictField(default=None)
    validation_errors = DictField(default={})
    exception = StringField(default="")
    bot = StringField(required=True)
    user = StringField(required=True)
    provider = StringField(required=True)
    sync_type = StringField(required=True)
    start_timestamp = DateTimeField(default=datetime.utcnow)
    end_timestamp = DateTimeField(default=None)
    status = StringField(default=None)
    sync_status = StringField(default=EVENT_STATUS.COMPLETED.value)

    meta = {"indexes": [{"fields": ["bot", "event_id", ("bot", "event_status", "-start_timestamp")]}]}


@auditlogger.log
@push_notification.apply
class CatalogProviderMapping(Auditlog):
    """
    Stores field mappings (meta and kv) for each bot and provider combination.
    """
    user = StringField(default="system")
    meta = {"strict": False}
    provider = StringField(required=True)
    meta_mappings = DictField(default=dict)
    kv_mappings = DictField(default=dict)
from datetime import datetime

from mongoengine import Document, StringField, IntField, FloatField, BooleanField, DateTimeField, DictField, ListField

from kairon.shared.crm.constants import LeadRecordStatus
from kairon.shared.data.constant import EVENT_STATUS

# These collections are shared with kairon-metering, which owns CRM administration, so class names (which give the
# collection names) and stored values must stay in step with com/kairon/crm/data_objects.py there.


class CRMClientDetails(Document):
    """The part of a bot's CRM tenant record that lead delivery reads. Written only by Metering."""
    bot = StringField(required=True)
    onboarding_status = StringField()
    site_name = StringField()
    lead_webhook_secret = StringField()    # encrypted with FERNET_KEY

    meta = {"strict": False, "auto_create_index": False}


class CRMLeadQualificationConfig(Document):
    """The company's qualification criteria, one per bot. Written only by Metering."""
    bot = StringField(required=True)
    prompt = StringField(required=True)
    version = IntField(default=1)
    enabled = BooleanField(default=True)
    min_confidence = FloatField(default=0.7)
    user = StringField()

    meta = {"strict": False, "auto_create_index": False}


class CRMLeadAnalysisState(Document):
    """Per-bot watermark plus a lease so the same bot is never analysed twice at the same time."""
    bot = StringField(required=True)
    watermark = FloatField(default=0.0)            # epoch seconds: conversations up to here have been handled
    lease_owner = StringField()
    lease_until = DateTimeField()
    generation = IntField(default=0)               # grows with every lease taken: the fencing token of a run
    last_run_at = DateTimeField()
    last_run_stats = DictField()
    last_error = StringField()

    meta = {"indexes": [{"fields": ["bot"], "unique": True}]}


class CRMLeadAnalysisRecord(Document):
    """One row per (bot, sender): idempotency, retry state and the permanent-failure view."""
    bot = StringField(required=True)
    sender_id = StringField(required=True)
    status = StringField(required=True, choices=[s.value for s in LeadRecordStatus])
    last_message_ts = FloatField(default=0.0)
    prompt_version = IntField()
    confidence = FloatField()
    reason = StringField()
    lead_fields = DictField()
    event_id = StringField()
    attempts = IntField(default=0)
    next_attempt_at = DateTimeField()
    last_error = StringField()
    dispatched_at = DateTimeField()
    lease_generation = IntField()                  # generation of the lease that last wrote this row
    updated_at = DateTimeField(default=datetime.utcnow)

    meta = {
        "indexes": [
            {"fields": ["bot", "sender_id"], "unique": True},
            {"fields": ["bot", "status", "next_attempt_at"]},
        ]
    }


class CRMLeadPromptTest(Document):
    """A prompt test requested in Metering and executed here. Expires by the TTL index Metering declares."""
    bot = StringField(required=True)
    user = StringField(required=True)
    prompt = StringField(required=True)
    conversation = ListField(DictField())
    status = StringField(default=EVENT_STATUS.ENQUEUED.value)
    result = DictField()
    exception = StringField()
    timestamp = DateTimeField(default=datetime.utcnow)
    expire_at = DateTimeField()

    meta = {"strict": False, "auto_create_index": False}

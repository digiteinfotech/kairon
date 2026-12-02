"""
Lead analysis. The dispatcher picks the bots that have something to do and triggers one task per bot; each task runs
`run_bot` for its bot only. Nothing here runs on the API or action server.

Coordination is a per-bot lease in Mongo (atomic upsert) with an expiry, so overlapping runs skip a busy bot and a
crashed task cannot block it for ever. Progress is a per-bot watermark plus a per-sender record, so a rerun never sends
the same lead twice (stable event id, and the connector also dedupes on the conversation id).
"""
import hashlib
import socket
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, NamedTuple, Optional, Text, Tuple

from loguru import logger
from mongoengine import NotUniqueError
from mongoengine.errors import SaveConditionError

from kairon.exceptions import AppException
from kairon.history.processor import HistoryProcessor
from kairon.shared.constants import FLATTENED_CONVERSATIONS
from kairon.shared.crm.constants import (
    CALLBACK_MESSAGE_TAG, CONNECTOR_WEBHOOK_PATH, CRMOnboardingStatus, FINAL_LEAD_STATUSES, LEAD_ANALYSIS_USER,
    LEAD_QUALIFIED_EVENT, LeadRecordStatus, MAX_ERROR_LENGTH, MAX_TEST_TEXT, MAX_TEST_TURNS, RETRYABLE_LEAD_STATUSES,
    TRANSIENT_HTTP_STATUS, USER_TURN_TYPE,
)
from kairon.shared.crm.data_objects import (
    CRMClientDetails, CRMLeadAnalysisRecord, CRMLeadAnalysisState, CRMLeadPromptTest, CRMLeadQualificationConfig,
)
from kairon.shared.crm.lead_sender import CRMLeadSender
from kairon.shared.crm.qualifier import format_transcript, qualify
from kairon.shared.data.processor import MongoProcessor
from kairon.shared.utils import Utility


def lead_config(key: Text):
    return Utility.environment["crm"]["lead_analysis"][key]


def lead_event_id(bot: Text, sender_id: Text) -> Text:
    """Deterministic per user: the same qualification always has the same event id, so a retry is a duplicate."""
    return "evt_lead_" + hashlib.sha256(f"{bot}\x00{sender_id}".encode("utf-8")).hexdigest()[:32]


class LeaseLost(Exception):
    """Another run holds the bot now: this one must stop before it writes anything or contacts the CRM."""


class LeadBatch(NamedTuple):
    """What stays the same for every sender of one bot's run."""
    bot: Text
    until: float
    config: Any
    tenant: Any
    stats: Dict[Text, int]


class ConversationSource:
    """Reads the flattened conversation collection, always bounded by a time window and a limit."""

    @staticmethod
    def changed_senders(bot: Text, after_ts: float, until_ts: float, limit: int,
                        inclusive: bool = False) -> List[Tuple[Text, float]]:
        """Senders with a message in (after_ts, until_ts], oldest activity first, as (sender_id, newest_ts)."""
        client = HistoryProcessor.get_mongo_connection()
        with client as client:
            collection = client.get_database().get_collection(FLATTENED_CONVERSATIONS)
            rows = collection.aggregate([
                {"$match": {"bot": bot, "type": USER_TURN_TYPE, "tag": {"$ne": CALLBACK_MESSAGE_TAG},
                            "sender_id": {"$type": "string", "$ne": ""},
                            "timestamp": {("$gte" if inclusive else "$gt"): after_ts, "$lte": until_ts}}},
                {"$group": {"_id": "$sender_id", "last_ts": {"$max": "$timestamp"}}},
                {"$sort": {"last_ts": 1}},
                {"$limit": limit},
            ], allowDiskUse=False)
            return [(r["_id"], float(r["last_ts"])) for r in rows]

    @staticmethod
    def history(bot: Text, sender_id: Text, until_ts: float, max_turns: int) -> List[Dict[Text, Any]]:
        """Most recent `max_turns` turns up to `until_ts`, oldest first, as [{ts, user, bot}]."""
        client = HistoryProcessor.get_mongo_connection()
        with client as client:
            collection = client.get_database().get_collection(FLATTENED_CONVERSATIONS)
            rows = list(collection.find(
                {"bot": bot, "type": USER_TURN_TYPE, "tag": {"$ne": CALLBACK_MESSAGE_TAG}, "sender_id": sender_id,
                 "timestamp": {"$lte": until_ts}},
                {"_id": 0, "timestamp": 1, "data.user_input": 1, "data.bot_response": 1},
            ).sort("timestamp", -1).limit(max_turns))
        turns = []
        for row in reversed(rows):
            data = row.get("data") or {}
            bot_text = " ".join(
                (r.get("text") or "").strip() for r in (data.get("bot_response") or []) if isinstance(r, dict)
            ).strip()
            turns.append({"ts": float(row.get("timestamp") or 0), "user": data.get("user_input") or "",
                          "bot": bot_text})
        return turns


class LeadAnalysisProcessor:

    def __init__(self, worker_id: Optional[Text] = None, now_fn=time.time):
        self.worker_id = worker_id or f"{socket.gethostname()}:{uuid.uuid4().hex[:8]}"
        self.now_fn = now_fn
        self.generation = 0         # the fencing token of the lease this run holds

    # ------------------------------------------------------------------ which bots have something to do

    @staticmethod
    def bots_least_recently_run_first() -> List[Text]:
        """Bots with qualification switched on: never run first, then the one that ran longest ago."""
        bots = [c.bot for c in CRMLeadQualificationConfig.objects(enabled=True).only("bot")]
        last_run = {s.bot: s.last_run_at for s in CRMLeadAnalysisState.objects(bot__in=bots).only("bot", "last_run_at")}
        return sorted(bots, key=lambda b: (last_run.get(b) or datetime.min, b))

    @staticmethod
    def ready_tenant(bot: Text) -> Optional[CRMClientDetails]:
        """The tenant leads go to, when CRM is switched on for the bot and provisioning has completed."""
        if not MongoProcessor.is_crm_enabled(bot):
            return None
        tenant = CRMClientDetails.objects(bot=bot).first()
        if not tenant or tenant.onboarding_status != CRMOnboardingStatus.completed.value or not tenant.site_name:
            return None
        return tenant

    def is_locked(self, bot: Text) -> bool:
        state = CRMLeadAnalysisState.objects(bot=bot).first()
        return bool(state and state.lease_until and state.lease_until > self._utcnow())

    def has_work(self, bot: Text) -> bool:
        """A failed lead due for retry, or a message that arrived since it was last analysed."""
        if self._due_retries(bot, set(), limit=1):
            return True
        until = self.now_fn() - lead_config("idle_seconds")
        state = CRMLeadAnalysisState.objects(bot=bot).first()
        cursor = self._window_start(state)
        page_size = max(lead_config("batch_size") * 2, 100)
        while True:
            page = ConversationSource.changed_senders(bot, cursor, until, page_size)
            records = {r.sender_id: r for r in CRMLeadAnalysisRecord.objects(
                bot=bot, sender_id__in=[sender for sender, _ in page])}
            for sender, last_ts in page:
                record = records.get(sender)
                if not record or (record.status not in FINAL_LEAD_STATUSES and last_ts > (record.last_message_ts or 0)):
                    return True
            if len(page) < page_size:
                return False
            cursor = page[-1][1]

    def purge_expired_lead_data(self) -> int:
        """Contact details are cleared from records that will never be delivered once `retention_days` old."""
        cutoff = self._utcnow() - timedelta(days=lead_config("retention_days"))
        return CRMLeadAnalysisRecord.objects(
            status__in=[LeadRecordStatus.failed_permanent.value, LeadRecordStatus.needs_contact.value],
            updated_at__lt=cutoff, lead_fields__ne={},
        ).update(set__lead_fields={})

    @staticmethod
    def record_trigger_failure(bot: Text, error: Text):
        CRMLeadAnalysisState.objects(bot=bot).update_one(upsert=True, set__last_error=error[:MAX_ERROR_LENGTH])

    # ------------------------------------------------------------------ per bot

    def run_bot(self, bot: Text) -> Optional[Dict[Text, int]]:
        """Analyses one bot. Returns None when another run holds it, {} when there is nothing to analyse for it."""
        tenant = self.ready_tenant(bot)
        config = CRMLeadQualificationConfig.objects(bot=bot, enabled=True).first()
        if not tenant or not config:
            return {}
        if not self._acquire(bot):
            return None
        stats = {"analysed": 0, "qualified": 0, "dispatched": 0, "errors": 0, "senders": 0}
        error = None
        watermark = None
        try:
            watermark = self._analyse(bot, config, tenant, stats)
        except Exception as e:
            error = type(e).__name__          # the text may quote chat or contact data
            raise
        finally:
            fields = {"set__last_run_at": datetime.utcnow(), "set__last_run_stats": stats}
            if error:
                fields["set__last_error"] = error
            else:
                fields["set__watermark"] = watermark
                fields["unset__last_error"] = True
            self._release(bot, **fields)
        return stats

    def _analyse(self, bot, config, tenant, stats) -> float:
        """Processes new and retryable senders until the batch or the task time is used up; returns the new watermark."""
        now = self.now_fn()
        state = CRMLeadAnalysisState.objects(bot=bot).first()
        until = now - lead_config("idle_seconds")
        watermark = state.watermark or (now - lead_config("initial_backfill_seconds"))
        started = time.monotonic()

        def out_of_time() -> bool:
            return time.monotonic() - started > lead_config("task_timeout_seconds")

        job = LeadBatch(bot, until, config, tenant, stats)
        seen, last_done_ts, exhausted = self._analyse_new_senders(job, self._window_start(state), out_of_time)
        self._retry_due(job, seen, out_of_time)
        new_mark = until if exhausted else (last_done_ts or watermark)
        return max(watermark, new_mark)

    def _analyse_new_senders(self, job, after, out_of_time):
        """
        Pages through the senders with new messages. Returns (senders seen, time of the last one handled, whether
        every sender in the window was reached).
        """
        batch = lead_config("batch_size")
        page_size = max(batch * 2, 100)
        cursor, seen, work, last_done_ts = after, set(), 0, None

        def done() -> bool:
            return work >= batch or out_of_time()

        while not done():
            page = ConversationSource.changed_senders(job.bot, cursor, job.until, page_size, inclusive=cursor != after)
            fresh = [(sid, ts) for sid, ts in page if sid not in seen]
            records = {r.sender_id: r for r in CRMLeadAnalysisRecord.objects(
                bot=job.bot, sender_id__in=[sid for sid, _ in fresh])}
            for sender_id, last_ts in fresh:
                seen.add(sender_id)
                job.stats["senders"] += 1
                if self._process_sender(job, sender_id, last_ts, records.get(sender_id)):
                    work += 1
                last_done_ts = last_ts
                if done():
                    break
            if done():
                break
            if len(page) < page_size:
                return seen, last_done_ts, True
            # a full page of senders already seen would never advance: step past the shared timestamp
            cursor = page[-1][1] if fresh else page[-1][1] + 1e-6
        return seen, last_done_ts, False

    def _retry_due(self, job, seen, out_of_time):
        for record in ([] if out_of_time() else self._due_retries(job.bot, seen)):
            if out_of_time():
                break
            self._process_sender(job, record.sender_id, record.last_message_ts, record)

    def _window_start(self, state) -> float:
        """A little behind the watermark, to catch late-written messages."""
        watermark = (state.watermark if state else None) or (self.now_fn() - lead_config("initial_backfill_seconds"))
        return max(0.0, watermark - lead_config("lookback_seconds"))

    def _utcnow(self) -> datetime:
        return datetime.utcfromtimestamp(self.now_fn())

    def _acquire(self, bot: Text) -> bool:
        now = self._utcnow()
        # never shorter than the longest a task may run, or a second run could start while this one is working
        ttl = max(lead_config("lock_ttl_seconds"),
                  lead_config("task_timeout_seconds") + lead_config("task_timeout_grace_seconds"))
        until = now + timedelta(seconds=ttl)
        try:
            CRMLeadAnalysisState.objects(bot=bot).filter(
                __raw__={"$or": [{"lease_until": None}, {"lease_until": {"$lt": now}}]}
            ).update_one(upsert=True, set__lease_owner=self.worker_id, set__lease_until=until, inc__generation=1)
        except NotUniqueError:
            return False  # the row exists and another worker's unexpired lease did not match the filter
        state = CRMLeadAnalysisState.objects(bot=bot).first()
        if not (state and state.lease_owner == self.worker_id):
            return False
        self.generation = state.generation
        return True

    def _require_lease(self, bot: Text):
        state = CRMLeadAnalysisState.objects(bot=bot).only("lease_owner", "lease_until").first()
        if not (state and state.lease_owner == self.worker_id and state.lease_until and state.lease_until > self._utcnow()):
            raise LeaseLost(bot)

    def _release(self, bot: Text, **fields):
        CRMLeadAnalysisState.objects(bot=bot, lease_owner=self.worker_id).update_one(
            set__lease_until=None, unset__lease_owner=True, **fields)

    def _due_retries(self, bot: Text, already: set, limit: int = None):
        rows = CRMLeadAnalysisRecord.objects(
            bot=bot, status__in=list(RETRYABLE_LEAD_STATUSES), next_attempt_at__lte=self._utcnow(),
        ).order_by("next_attempt_at").limit(limit or lead_config("retry_batch_size"))
        return [r for r in rows if r.sender_id not in already]

    # ------------------------------------------------------------------ per sender

    def _process_sender(self, job, sender_id, last_ts, record=None) -> bool:
        """Returns True when it spent real work (an LLM call or a delivery attempt), which is what batches count."""
        bot, until, config, tenant, stats = job
        try:
            self._require_lease(bot)
            if record and record.status in FINAL_LEAD_STATUSES:
                return False
            has_new_messages = (not record) or last_ts > (record.last_message_ts or 0)
            if record and not has_new_messages and record.status in (
                LeadRecordStatus.unqualified.value, LeadRecordStatus.needs_contact.value
            ):
                return False
            if record and not has_new_messages and record.next_attempt_at and record.next_attempt_at > self._utcnow():
                return False        # backing off: _due_retries picks it up when the time comes
            if record is None:
                record = CRMLeadAnalysisRecord(bot=bot, sender_id=sender_id,
                                               status=LeadRecordStatus.analysis_failed.value)

            if record.status == LeadRecordStatus.qualified.value and not has_new_messages and record.lead_fields:
                self._dispatch(bot, record, tenant, None, stats)   # delivery retry: no second LLM call
                return True

            turns = ConversationSource.history(bot, sender_id, until, lead_config("max_history_turns"))
            if not turns:
                return False
            record.last_message_ts = max(t["ts"] for t in turns)
            stats["analysed"] += 1
            self._qualify(bot, record, config, tenant, turns, stats)
            return True
        except LeaseLost:
            raise
        except Exception as e:  # one user must not abort the batch
            logger.error(f"[LeadAnalysis] bot={bot} sender processing failed: {type(e).__name__}")
            if record and record.status in FINAL_LEAD_STATUSES:
                stats["errors"] += 1
            else:       # kept as a retryable record, so the sender is not lost once the watermark moves on
                self._fail(record or CRMLeadAnalysisRecord(bot=bot, sender_id=sender_id, last_message_ts=last_ts,
                                                           status=LeadRecordStatus.analysis_failed.value),
                           f"processing: {type(e).__name__}", stats)
            return True

    def _qualify(self, bot, record, config, tenant, turns, stats):
        try:
            result, fields = qualify(bot, LEAD_ANALYSIS_USER, config.prompt, turns)
        except AppException as e:
            self._require_lease(bot)
            self._fail(record, str(e), stats, analysis=True)
            return
        self._require_lease(bot)        # the LLM call is the long step; the lease may have run out during it
        record.prompt_version = config.version
        record.confidence = result.confidence
        record.reason = result.reason
        record.attempts = 0
        record.last_error = None
        if not (result.qualifies_as_lead and result.confidence >= config.min_confidence):
            record.status = LeadRecordStatus.unqualified.value
            record.lead_fields = {}
            self._save(record)
            return
        record.lead_fields = {k: v for k, v in fields.dict().items() if v}
        if not (fields.email or fields.phone):
            record.status = LeadRecordStatus.needs_contact.value   # re-evaluated when the user writes again
            self._save(record)
            return
        record.status = LeadRecordStatus.qualified.value
        stats["qualified"] += 1
        self._save(record)
        self._dispatch(bot, record, tenant, turns, stats)

    def _dispatch(self, bot, record, tenant, turns, stats):
        if turns is None:
            turns = ConversationSource.history(bot, record.sender_id, record.last_message_ts,
                                               lead_config("max_history_turns"))
        self._require_lease(bot)
        # The lease cannot cover the network call, so a lead may be sent and its delivery not recorded. The resend is
        # safe: the connector answers a repeated event_id with HTTP 200 ("duplicate_ignored", cached for 24 hours) and
        # the CRM keeps one lead per conversation id.
        event_id = lead_event_id(bot, record.sender_id)
        payload = self._lead_payload(bot, record, format_transcript(turns, lead_config("max_transcript_chars")))
        try:
            if not tenant.lead_webhook_secret:
                raise AppException("Lead webhook secret not configured for this bot.")
            url = Utility.environment["crm"]["bench"]["base_url"].rstrip("/") + CONNECTOR_WEBHOOK_PATH
            outcome = CRMLeadSender.send(url, Utility.decrypt_message(tenant.lead_webhook_secret),
                                         tenant.site_name, LEAD_QUALIFIED_EVENT, event_id, payload)
        except LeaseLost:
            raise
        except Exception as e:
            self._fail(record, f"dispatch: {type(e).__name__}", stats)
            return
        self._record_delivery(record, event_id, outcome, stats)

    @staticmethod
    def _lead_payload(bot, record, transcript: Text) -> Dict[Text, Any]:
        lead = record.lead_fields or {}
        details = {key: lead.get(key) or "" for key in ("first_name", "last_name", "email", "phone", "company")}
        name = " ".join(p for p in (details["first_name"], details["last_name"]) if p)
        return {
            "bot_id": bot,
            "conversation_id": record.sender_id,
            "summary": f"Qualified by AI analysis: {record.reason or ''}"[:500],
            "transcript": transcript,
            "lead_data": {"name": name, **details},
            "qualification_score": int(round((record.confidence or 0) * 100)),
            "intent": "", "budget": "", "industry": "",
        }

    def _record_delivery(self, record, event_id: Text, outcome: Dict[Text, Any], stats):
        status = outcome.get("status_code")
        if outcome.get("success"):
            record.status = LeadRecordStatus.dispatched.value
            record.event_id = event_id
            record.dispatched_at = datetime.utcnow()
            record.next_attempt_at = None
            record.last_error = None
            record.lead_fields = {}         # delivered: the lead now lives in the CRM, no copy of the contact is kept
            stats["dispatched"] += 1
            self._save(record)
        elif status in TRANSIENT_HTTP_STATUS or (status or 0) >= 500:
            self._fail(record, f"dispatch: HTTP {status}", stats)
        else:
            self._fail(record, f"dispatch rejected: HTTP {status}", stats, permanent=True)

    def _fail(self, record, message, stats, analysis=False, permanent=False):
        record.attempts = (record.attempts or 0) + 1
        record.last_error = message[:MAX_ERROR_LENGTH]
        stats["errors"] += 1
        if analysis:
            record.status = LeadRecordStatus.analysis_failed.value
        if permanent or record.attempts >= lead_config("max_attempts"):
            record.status = LeadRecordStatus.failed_permanent.value
            record.next_attempt_at = None
        else:
            delay = min(lead_config("backoff_base_seconds") * (2 ** (record.attempts - 1)),
                        lead_config("backoff_cap_seconds"))
            record.next_attempt_at = self._utcnow() + timedelta(seconds=delay)
        self._save(record)

    def _save(self, record):
        """
        Every write of a result passes here. The lease is checked first, and the write itself is fenced: a row last
        written under a newer lease generation is never overwritten by a run holding an older one.
        """
        self._require_lease(record.bot)
        record.updated_at = datetime.utcnow()
        record.lease_generation = self.generation
        unfenced = [{"lease_generation": {"$exists": False}}, {"lease_generation": None}]
        try:
            record.save(save_condition={"__raw__": {"$or": unfenced + [{"lease_generation": {"$lte": self.generation}}]}})
        except (SaveConditionError, NotUniqueError):
            raise LeaseLost(record.bot) from None


class LeadPromptTestProcessor:

    @staticmethod
    def run(bot: Text, test_id: Text) -> Dict[Text, Any]:
        """Runs the qualifier on the sample conversation of a stored test. Nothing is sent to the CRM."""
        test = CRMLeadPromptTest.objects(id=test_id, bot=bot).first()
        if not test:
            raise AppException("Prompt test not found.")
        turns = [{"user": str(t.get("user") or "")[:MAX_TEST_TEXT], "bot": str(t.get("bot") or "")[:MAX_TEST_TEXT]}
                 for t in test.conversation[:MAX_TEST_TURNS]]
        result, fields = qualify(bot, test.user, test.prompt, turns)
        return {"qualifies_as_lead": result.qualifies_as_lead, "confidence": result.confidence,
                "reason": result.reason, "lead_fields": fields.dict(), "dispatched": False}

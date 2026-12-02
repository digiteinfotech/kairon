from typing import Text

from loguru import logger

from kairon.events.definitions.base import EventsBase
from kairon.events.definitions.crm_lead_analysis import CRMLeadAnalysisEvent
from kairon.shared.constants import EventClass
from kairon.shared.crm.constants import DISPATCH_SCHEDULE_ID, SYSTEM_BOT, SYSTEM_USER
from kairon.shared.crm.processor import LeadAnalysisProcessor, lead_config
from kairon.exceptions import AppException
from kairon.shared.utils import Utility


class CRMLeadDispatchEvent(EventsBase):
    """
    Scheduled event that triggers one lead analysis task for every bot with something to do. It analyses nothing.
    """

    def __init__(self, bot: Text = SYSTEM_BOT, user: Text = SYSTEM_USER, **kwargs):
        self.bot = bot
        self.user = user

    def validate(self):
        return True

    def enqueue(self, **kwargs):
        """
        Send event to event server.
        """
        Utility.request_event_server(EventClass.crm_lead_dispatch, self.payload())

    def execute(self, **kwargs):
        processor = LeadAnalysisProcessor()
        summary = {"triggered": 0, "failed": 0, "deferred": 0, "skipped_idle": 0, "skipped_locked": 0,
                   "skipped_not_ready": 0, "purged_lead_data": processor.purge_expired_lead_data()}
        for bot in processor.bots_least_recently_run_first():
            try:
                self._consider(processor, bot, summary)
            except Exception as e:  # one bot must never stop the others
                logger.error(f"[CRMLeadDispatch] bot={bot} could not be triggered: {type(e).__name__}")
                summary["failed"] += 1
                try:
                    processor.record_trigger_failure(bot, f"trigger: {type(e).__name__}")
                except Exception as record_error:   # recording the failure must not stop the others either
                    logger.error(f"[CRMLeadDispatch] bot={bot} failure not recorded: {type(record_error).__name__}")
        logger.info(f"[CRMLeadDispatch] cycle complete: {summary}")
        return summary

    def _consider(self, processor: LeadAnalysisProcessor, bot: Text, summary: dict):
        if not processor.ready_tenant(bot):
            summary["skipped_not_ready"] += 1
        elif processor.is_locked(bot):
            summary["skipped_locked"] += 1
        elif not processor.has_work(bot):
            summary["skipped_idle"] += 1
        elif summary["triggered"] >= lead_config("max_bots_per_cycle"):
            summary["deferred"] += 1       # least recently run goes first, so it is picked up next cycle
        else:
            CRMLeadAnalysisEvent(bot, self.user).enqueue()
            summary["triggered"] += 1

    def payload(self):
        return {"bot": self.bot, "user": self.user, "event_id": DISPATCH_SCHEDULE_ID}

    @staticmethod
    def register_schedule():
        """Registers, or updates, the single dispatch job on the event server with the configured cron."""
        payload = CRMLeadDispatchEvent().payload()
        schedule = {"is_scheduled": True, "cron_exp": lead_config("cron"), "timezone": lead_config("timezone")}
        try:
            Utility.request_event_server(EventClass.crm_lead_dispatch, payload, method="PUT", **schedule)
        except AppException:
            Utility.request_event_server(EventClass.crm_lead_dispatch, payload, method="POST", **schedule)

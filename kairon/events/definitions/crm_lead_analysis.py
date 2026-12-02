import time
from typing import Text

from loguru import logger

from kairon.events.definitions.base import EventsBase
from kairon.exceptions import AppException
from kairon.shared.cloud.utils import CloudUtility
from kairon.shared.constants import EventClass
from kairon.shared.crm.processor import LeadAnalysisProcessor
from kairon.shared.data.constant import EVENT_STATUS, TASK_TYPE
from kairon.shared.data.processor import MongoProcessor
from kairon.shared.utils import Utility


class CRMLeadAnalysisEvent(EventsBase):
    """
    Lead analysis for one bot: read its conversations, qualify them and post qualified leads to the CRM.
    """

    def __init__(self, bot: Text, user: Text, **kwargs):
        self.bot = bot
        self.user = user
        self.executor_log_id = None     # the active run's log record, so a timeout updates it

    def validate(self):
        if not MongoProcessor.is_crm_enabled(self.bot):
            raise AppException("CRM integration is not enabled")

    def enqueue(self, **kwargs):
        """
        Send event to event server.
        """
        Utility.request_event_server(EventClass.crm_lead_analysis, {"bot": self.bot, "user": self.user})

    def execute(self, **kwargs):
        start = time.time()
        executor_log_id = self.executor_log_id = self.log(EVENT_STATUS.INITIATED)
        try:
            stats = LeadAnalysisProcessor().run_bot(self.bot)
        except Exception as e:
            logger.error(f"[CRMLeadAnalysis] bot={self.bot} failed: {type(e).__name__}")
            self.log(EVENT_STATUS.FAIL, executor_log_id=executor_log_id, exception=type(e).__name__,
                     elapsed_time=time.time() - start)
            # raised without the cause: the executor logs whatever escapes, and the text may quote chat or contact data
            raise AppException(f"Lead analysis failed: {type(e).__name__}") from None
        response = {"skipped": "another run holds this bot"} if stats is None else stats
        self.log(EVENT_STATUS.COMPLETED, executor_log_id=executor_log_id, response=response,
                 elapsed_time=time.time() - start)
        return response

    def log(self, status: EVENT_STATUS, **kwargs):
        """Records the run in the executor logs."""
        return CloudUtility.log_task(event_class=EventClass.crm_lead_analysis, task_type=TASK_TYPE.EVENT.value,
                                     data={"bot": self.bot, "user": self.user}, status=status, from_executor=True,
                                     **kwargs)

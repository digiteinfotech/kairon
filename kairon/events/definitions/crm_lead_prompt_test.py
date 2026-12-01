from typing import Text

from loguru import logger

from kairon.events.definitions.base import EventsBase
from kairon.exceptions import AppException
from kairon.shared.constants import EventClass
from kairon.shared.crm.constants import MAX_ERROR_LENGTH
from kairon.shared.crm.data_objects import CRMLeadPromptTest
from kairon.shared.crm.processor import LeadPromptTestProcessor
from kairon.shared.data.constant import EVENT_STATUS
from kairon.shared.utils import Utility


class CRMLeadPromptTestEvent(EventsBase):
    """
    Runs the lead qualifier on a sample conversation and stores the result for Metering to read. Only the test id
    travels in the event, so the conversation never appears in executor logs.
    """

    def __init__(self, bot: Text, user: Text, **kwargs):
        self.bot = bot
        self.user = user
        self.test_id = kwargs.get("test_id")

    def validate(self):
        if Utility.check_empty_string(self.test_id):
            raise AppException("test_id is required")

    def enqueue(self, **kwargs):
        """
        Send event to event server.
        """
        self.validate()
        Utility.request_event_server(EventClass.crm_lead_prompt_test,
                                     {"bot": self.bot, "user": self.user, "test_id": self.test_id})

    def execute(self, **kwargs):
        self.test_id = kwargs.get("test_id") or self.test_id
        self.validate()
        tests = CRMLeadPromptTest.objects(id=self.test_id, bot=self.bot)
        tests.update_one(set__status=EVENT_STATUS.INPROGRESS.value)
        try:
            result = LeadPromptTestProcessor.run(self.bot, self.test_id)
            tests.update_one(set__status=EVENT_STATUS.COMPLETED.value, set__result=result)
        except Exception as e:
            logger.error(f"[CRMLeadPromptTest] bot={self.bot} failed: {type(e).__name__}")
            message = str(e) if isinstance(e, AppException) else f"{type(e).__name__}"
            tests.update_one(set__status=EVENT_STATUS.FAIL.value, set__exception=message[:MAX_ERROR_LENGTH])

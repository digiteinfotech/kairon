import ast
import json
from typing import Dict, Optional, Text

from loguru import logger

from kairon.exceptions import AppException
from kairon.shared.constants import TriggerCondition
from kairon.shared.pyscript import monty_backend
from kairon.shared.pyscript.script_auth import script_request_bot
from kairon.shared.pyscript.script_bind import bind_script_args, limit_calls, max_script_emails, reject_oversize_source

ANALYTICS_TIMEOUT = 600


class AnalyticsRunner():

    def execute(self, source_code: Text, predefined_objects: Optional[Dict] = None, **kwargs):
        from kairon.shared.pyscript.callback_pyscript_utils import CallbackScriptUtility
        from kairon.shared.concurrency.actors.utils import PyscriptUtility
        from kairon.shared.pyscript.shared_pyscript_utils import PyscriptSharedUtility
        from kairon.shared.analytics.analytics_pipeline_processor import AnalyticsPipelineProcessor
        predefined_objects = predefined_objects or {}

        try:
            reject_oversize_source(source_code)
            ast.parse(source_code)
        except Exception as e:
            logger.exception(e)
            raise AppException(f"Validation failed: {e}")

        slot = predefined_objects.get("slot") if isinstance(predefined_objects.get("slot"), dict) else {}
        bot = script_request_bot(predefined_objects) or None
        user = slot.get("user")

        safe_objects = {
            "add_data": bind_script_args(PyscriptSharedUtility.add_data, bot=bot),
            "get_data": bind_script_args(PyscriptSharedUtility.get_data, bot=bot),
            "delete_data": bind_script_args(PyscriptSharedUtility.delete_data, bot=bot),
            "update_data": bind_script_args(PyscriptSharedUtility.update_data, bot=bot),
            "add_data_analytics": bind_script_args(CallbackScriptUtility.add_data_analytics, bot=bot),
            "get_data_analytics": bind_script_args(CallbackScriptUtility.get_data_analytics, bot=bot),
            "mark_as_processed": bind_script_args(CallbackScriptUtility.mark_as_processed, bot=bot),
            "update_data_analytics": bind_script_args(CallbackScriptUtility.update_data_analytics, bot=bot),
            "delete_data_analytics": bind_script_args(CallbackScriptUtility.delete_data_analytics, bot=bot),
            "extract_data": bind_script_args(CallbackScriptUtility.extract_data, bot=bot, user=user),
            "process_instruction": bind_script_args(CallbackScriptUtility.process_instruction, bot=bot, user=user),
            "get_embedding": bind_script_args(CallbackScriptUtility.get_embedding, bot=bot, user=user),
            "_openai_chat": bind_script_args(CallbackScriptUtility.openai_chat, bot=bot),
            "upsert_embedding": bind_script_args(CallbackScriptUtility.upsert_embedding, bot=bot),
            "create_vector_collection": bind_script_args(CallbackScriptUtility.create_vector_collection, bot=bot),
            "send_email": limit_calls(bind_script_args(CallbackScriptUtility.send_email, bot=bot),
                                      max_script_emails(), "emails"),
            "srtp_time": PyscriptUtility.srtptime,
            "srtf_time": PyscriptUtility.srtftime,
            "url_parse": PyscriptUtility.url_parse_quote_plus,
        }
        action = predefined_objects.get("config", {})
        try:
            variables = monty_backend.run(source_code, {**predefined_objects, **safe_objects}, ANALYTICS_TIMEOUT, analytics=True)
            triggers = action.get("triggers", [])
            if triggers:
                AnalyticsPipelineProcessor.trigger_email(triggers, TriggerCondition.success.value, bot)
            data = {k: v for k, v in variables.items() if not k.startswith("__") and k != "_print"}
            return {"success": True, "data": json.loads(json.dumps(data, default=str))}
        except Exception as e:
            msg = str(e)
            logger.exception(msg)
            triggers = action.get("triggers", [])
            if triggers:
                AnalyticsPipelineProcessor.trigger_email(triggers, TriggerCondition.failure.value, bot)
            raise AppException(f"Execution error: {msg}") from e

import json
import sys
import subprocess
from types import ModuleType
from datetime import datetime, date
from typing import Dict, Optional, Text, Callable

from RestrictedPython import compile_restricted
from loguru import logger

from kairon.exceptions import AppException
from kairon.shared.constants import TriggerCondition


class AnalyticsRunner():

    allowed_builtins = {
        "len": len,
        "range": range,
        "sorted": sorted,
        "min": min,
        "max": max,
        "sum": sum,
        "str": str,
        "int": int,
        "float": float,
        "bool": bool,
        "dict": dict,
        "list": list,
        "print": print,
    }

    def execute(self, source_code: Text, predefined_objects: Optional[Dict] = None, **kwargs):
        from kairon.shared.analytics.analytics_pipeline_processor import AnalyticsPipelineProcessor
        predefined_objects = predefined_objects or {}

        try:
            compile_restricted(source_code, filename="<inline>", mode="exec")
        except Exception as e:
            logger.exception(e)
            raise AppException(f"Validation failed: {e}")

        bot = predefined_objects.get("slot", {}).get("bot")
        user = predefined_objects.get("slot", {}).get("user")

        safe_globals = [
            "add_data",
            "get_data",
            "delete_data",
            "update_data",
            "add_data_analytics",
            "get_data_analytics",
            "mark_as_processed",
            "update_data_analytics",
            "delete_data_analytics",
            "extract_data",
            "process_instruction",
            "create_vector_collection",
            "send_email",
            "srtp_time",
            "srtf_time",
            "url_parse",
            "bs4",
            "html",
            "requests",
            "json",
            "__builtins__",
        ]

        input_payload = json.dumps({
            "source_code": source_code,
            "safe_globals": safe_globals,
            "predefined_objects":predefined_objects,
            "bot": bot,
        }, default=str)
        action = predefined_objects.get("config", {})
        try:
            process = subprocess.Popen(
                [sys.executable, "-m", "kairon.shared.pyscript.analytics_worker"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True
            )

            stdout, stderr = process.communicate(input=input_payload, timeout=600)

            if process.returncode != 0:
                raise AppException(f"Subprocess error: {stdout.strip()}")

            triggers = action.get("triggers", [])
            if triggers:
                AnalyticsPipelineProcessor.trigger_email(triggers, TriggerCondition.success.value, bot)
            result = json.loads(stdout)
            return self.__cleanup(result)

        except Exception as e:
            msg = stdout.strip() if 'stdout' in locals() and stdout else str(e)
            logger.exception(msg)
            triggers = action.get("triggers", [])
            if triggers:
                AnalyticsPipelineProcessor.trigger_email(triggers, TriggerCondition.failure.value, bot)
            raise AppException(f"Execution error: {msg}") from e
    def __cleanup(self, values: Dict):
        clean = {}
        for k, v in values.items():
            if isinstance(v, Callable) or isinstance(v, ModuleType):
                continue
            if isinstance(v, datetime):
                v = v.isoformat()
            elif isinstance(v, date):
                v = v.isoformat()
            clean[k] = v
        return clean

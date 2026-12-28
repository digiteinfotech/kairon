from datetime import datetime, date
from blacksheep import JSONContent, TextContent, Response as BSResponse
from kairon.exceptions import AppException
from kairon.shared.actions.models import ActionParameterType
from httpx import Response
import httpx2
from types import ModuleType
from typing import Text, Dict, Callable
from AccessControl.SecurityInfo import allow_module
import json
from loguru import logger
from kairon.api.app.routers.bot.data import CognitionDataProcessor
from kairon.shared.callback.data_objects import CallbackResponseType
from kairon.shared.concurrency.actors.pyscript_runner import HOST_HELPERS
from kairon.shared.concurrency.orchestrator import ActorOrchestrator
from kairon.shared.constants import ActorType
from kairon.shared.pyscript.script_auth import script_bearer_ok, script_request_bot
from urllib.parse import urlparse


from kairon.shared.pyscript.callback_pyscript_utils import CallbackScriptUtility
from kairon.shared.pyscript.script_bind import bind_script_args as _bind, limit_calls, max_script_emails
from kairon.shared.pyscript.script_http import script_getattr, script_httpx, script_module
from kairon.shared.pyscript.shared_pyscript_utils import PyscriptSharedUtility

allow_module("datetime")
allow_module("time")
allow_module("_strptime")
allow_module("orjson")
cognition_processor = CognitionDataProcessor()




class CallbackUtility:

    @staticmethod
    def perform_cleanup(local_vars: Dict):
        logger.info(f"local_vars: {local_vars}")
        filtered_locals = {}
        if local_vars:
            for key, value in local_vars.items():
                if not isinstance(value, Callable) and not isinstance(value, ModuleType):
                    if isinstance(value, datetime):
                        value = value.strftime("%m/%d/%Y, %H:%M:%S")
                    elif isinstance(value, date):
                        value = value.strftime("%Y-%m-%d")
                    elif isinstance(value, (Response, httpx2.Response)):
                        value = value.text
                    filtered_locals[key] = value
        logger.info(f"filtered_vars: {filtered_locals}")
        return filtered_locals

    @staticmethod
    def execute_script(source_code: Text, predefined_objects: Dict = None):
        if not predefined_objects:
            predefined_objects = {}
        # Not logging source or objects: they carry tokens and customer data.
        logger.info("Executing callback script for bot: {}", predefined_objects.get("bot"))

        bot = predefined_objects.get("bot")
        channel = predefined_objects.get("channel")
        sender_id = predefined_objects.get("sender_id")

        predefined_objects['_getattr_'] = script_getattr
        predefined_objects.pop("requests", None)
        predefined_objects['httpx'] = script_httpx
        predefined_objects['json'] = script_module("json")
        predefined_objects['datetime']= datetime
        predefined_objects['add_schedule_job'] = _bind(CallbackScriptUtility.add_schedule_job, bot=bot,
                                                       sender_id=sender_id, channel=channel)
        predefined_objects['delete_schedule_job'] = _bind(PyscriptSharedUtility.delete_schedule_job, bot=bot)
        predefined_objects['send_email'] = limit_calls(_bind(CallbackScriptUtility.send_email, bot=bot),
                                                       max_script_emails(), "emails")
        predefined_objects['add_data'] = _bind(PyscriptSharedUtility.add_data, bot=bot)
        predefined_objects['get_data'] = _bind(PyscriptSharedUtility.get_data, bot=bot)
        predefined_objects['get_crud_metadata'] = _bind(PyscriptSharedUtility.get_crud_metadata, bot=bot)
        predefined_objects['delete_data'] = _bind(PyscriptSharedUtility.delete_data, bot=bot)
        predefined_objects['update_data'] = _bind(PyscriptSharedUtility.update_data, bot=bot)
        predefined_objects["generate_id"] = CallbackScriptUtility.generate_id
        predefined_objects["datetime_to_utc_timestamp"]=CallbackScriptUtility.datetime_to_utc_timestamp
        predefined_objects['decrypt_request'] = CallbackScriptUtility.decrypt_request
        predefined_objects['encrypt_response'] = CallbackScriptUtility.encrypt_response
        predefined_objects['create_callback'] = _bind(CallbackScriptUtility.create_callback,
                                                            bot=bot,
                                                            sender_id=sender_id,
                                                           channel=channel)
        predefined_objects['save_as_pdf'] = _bind(CallbackScriptUtility.save_as_pdf,
                                                            bot=bot, sender_id=sender_id)
        predefined_objects['add_data_analytics'] = _bind(CallbackScriptUtility.add_data_analytics, bot=bot)
        predefined_objects['get_data_analytics'] = _bind(CallbackScriptUtility.get_data_analytics, bot=bot)
        predefined_objects['mark_as_processed'] = _bind(CallbackScriptUtility.mark_as_processed, bot=bot)
        predefined_objects['delete_data_analytics'] = _bind(CallbackScriptUtility.delete_data_analytics, bot=bot)
        predefined_objects['update_data_analytics'] = _bind(CallbackScriptUtility.update_data_analytics, bot=bot)
        predefined_objects['get_decision'] = _bind(CallbackScriptUtility.get_decision, bot=bot)
        predefined_objects['get_completion'] = _bind(CallbackScriptUtility.get_completion, bot=bot)
        predefined_objects['get_transcription'] = _bind(CallbackScriptUtility.get_transcription, bot=bot)
        predefined_objects['set_store_branch_status'] = _bind(CallbackScriptUtility.set_store_branch_status, bot=bot)
        predefined_objects["invoke_agentic_flow"] = _bind(CallbackScriptUtility.invoke_agentic_flow,
                                                            bot=bot,
                                                            sender_id=sender_id,
                                                            channel=channel
                                                            )
        script_variables = ActorOrchestrator.run(
            ActorType.pyscript_runner.value, source_code=source_code, timeout=60,
            predefined_objects=predefined_objects, host_helpers=HOST_HELPERS,
        )
        return script_variables


    @staticmethod
    def pyscript_handler(event, context):
        output = {
            "statusCode": 200,
            "statusDescription": "200 OK",
            "isBase64Encoded": False,
            "headers": {
                "Content-Type": "application/json; charset=utf-8"
            },
            "body": None
        }
        data = event
        if isinstance(data, list):
            data = {item['name'].lower(): item['value'] for item in data}
        try:
            response = CallbackUtility.execute_script(data['source_code'], data.get('predefined_objects'))
            output["body"] = response
        except Exception as e:
            logger.exception(e)
            output["statusCode"] = 422
            output["body"] = str(e)

        logger.info(output)
        return output

    @staticmethod
    def script_caller_allowed(authorization: str, predefined_objects: Dict = None) -> bool:
        from kairon import Utility

        secret = Utility.environment["security"]["secret_key"]
        return script_bearer_ok(secret, authorization, script_request_bot(predefined_objects))

    @staticmethod
    def execute_main_pyscript(source_code: Text, predefined_objects: Dict = None, bind_host_helpers: bool = True):
        if not predefined_objects:
            predefined_objects = {}
        # Not logging source or objects: they carry tokens and customer data.
        logger.info("Executing callback script for bot: {}", predefined_objects.get("bot"))

        run_kwargs = {
            "source_code": source_code,
            "timeout": 60,
            "predefined_objects": predefined_objects,
        }
        # In-process and lambda callers keep helpers. The HTTP route sets this false without the action-server HMAC.
        if bind_host_helpers:
            run_kwargs["host_helpers"] = HOST_HELPERS
        script_variables = ActorOrchestrator.run(ActorType.pyscript_runner.value, **run_kwargs)
        return script_variables

    @staticmethod
    def main_pyscript_handler(event, context, bind_host_helpers: bool = True):
        output={
            "statusCode":200
        }
        data = event
        if isinstance(data, list):
            data = {item['name'].lower(): item['value'] for item in data}
        try:
            response = CallbackUtility.execute_main_pyscript(
                data['source_code'], data.get('predefined_objects'), bind_host_helpers=bind_host_helpers
            )
            output["body"] = response
        except Exception as e:
            logger.exception(e)
            output["statusCode"] = 422
            output["body"] = str(e)

        logger.info(output)
        return output

    @staticmethod
    def return_response(data: any, message : str, error_code: int, response_type: str, trace_id: str):
        resp_status_code = 200 if error_code == 0 else 422
        if response_type == CallbackResponseType.KAIRON_JSON.value:
            return BSResponse(
                status=resp_status_code,
                content=JSONContent({
                    "message": message,
                    "data": data,
                    "error_code": error_code,
                    "success": error_code == 0,
                    "trace_id": trace_id
                })
            )
        elif response_type == CallbackResponseType.JSON.value:
            return BSResponse(
                status=resp_status_code,
                content=JSONContent(data)
            )
        elif response_type == CallbackResponseType.TEXT.value:
            return BSResponse(
                status=resp_status_code,
                content=TextContent(str(data))
            )

    @staticmethod
    def error_response(message: str, status_code: int) -> BSResponse:
        """Standard error response."""
        return BSResponse(
            status=status_code,
            content=JSONContent(
                {
                    "message": message,
                    "error_code": 400,
                    "data": None,
                    "success": False,
                }
            ),
        )

    @staticmethod
    def resolve_redirect_url(redirect: dict, metadata: dict):
        if not redirect:
            return None

        redirect_type = redirect.get("type")
        redirect_value = redirect.get("value")

        if redirect_type == ActionParameterType.value.value:
            redirect_url = redirect_value

        elif redirect_type == ActionParameterType.slot.value:
            redirect_url = metadata.get(redirect_value)

        else:
            raise AppException("Invalid redirect type!")

        if not redirect_url:
            raise AppException("Redirect URL could not be resolved!")

        parsed_url = urlparse(redirect_url)

        if parsed_url.scheme not in ("http", "https"):
            raise AppException("Invalid redirect URL!")

        return redirect_url

    @staticmethod
    def redirect_response(redirect_url: str) -> BSResponse:
        """Return HTTP 302 redirect response."""
        return BSResponse(
            status=302,
            headers=[
                (b"Location", redirect_url.encode())
            ]

        )


import os
import resource
import traceback
import uuid
from types import ModuleType
from typing import Text, Dict, Optional, Callable
from datetime import datetime, date
from AccessControl.ZopeGuards import _safe_globals
from RestrictedPython import compile_restricted
from loguru import logger
from timeout_decorator import timeout_decorator

from kairon.exceptions import AppException
from ..actors.base import BaseActor
from AccessControl.SecurityInfo import allow_module
from kairon.shared.concurrency.actors.utils import PyscriptUtility
from kairon.shared.pyscript.script_bind import bind_script_args, pin_order_owner, pin_sender
from kairon.shared.pyscript.script_http import (
    drop_live_requests, install_script_import_guard, script_getattr, script_module,
)


allow_module("datetime")
allow_module("time")
allow_module("decimal")
allow_module("_strptime")
allow_module("orjson")

global_safe = _safe_globals
global_safe['_getattr_'] = script_getattr
global_safe['json'] = script_module("json")
global_safe['srtp_time'] = PyscriptUtility.srtptime
global_safe['srtf_time'] = PyscriptUtility.srtftime
global_safe['url_parse'] = PyscriptUtility.url_parse_quote_plus

DEFAULT_SCRIPT_TIMEOUT = int(os.environ.get("SCRIPT_TIMEOUT_SECONDS", 60))
SCRIPT_MAX_MEMORY_MB = int(os.environ.get("SCRIPT_MAX_MEMORY_MB", 1024))


def _limit_script_process(cpu_seconds: int):
    """Called in the forked script child only. Caps memory growth, CPU time and core dumps.

    The child is a fork of a large worker, so the address-space cap is current size + headroom,
    not an absolute number. Linux only; elsewhere the limits are skipped.
    """
    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        with open("/proc/self/statm") as statm:
            current = int(statm.read().split()[0]) * os.sysconf("SC_PAGE_SIZE")
        cap = current + SCRIPT_MAX_MEMORY_MB * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 5))
    except (OSError, ValueError) as e:
        logger.warning("Script resource limits not applied: {}", e)


# Identity token. True, a copied object, and a JSON field are not this object.
HOST_HELPERS = object()


class PyScriptRunner(BaseActor):

    @staticmethod
    def _is_script_error(exc: Exception) -> bool:
        """AppException and plain builtin errors keep their message; library errors (Mongo, HTTP) do not."""
        module = type(exc).__module__
        return (isinstance(exc, AppException) or module == "builtins"
                or module.split(".")[0] in ("AccessControl", "RestrictedPython", "zExceptions"))

    @staticmethod
    def _format_script_error(src_code: Text, exc: Exception, ref: Optional[Text] = None) -> str:
        shown = f"Helper failed (ref: {ref})" if ref else f"{type(exc).__name__}: {exc}"
        exc_tb = exc.__traceback__
        filename = '<inline code>'
        lines = src_code.splitlines()

        error_details = []

        for frame in traceback.extract_tb(exc_tb):
            if frame.filename == filename:
                line_number = frame.lineno

                source_line = (
                    lines[line_number - 1].strip()
                    if 1 <= line_number <= len(lines)
                    else ""
                )

                error_details.append(
                    f"Error on Line {line_number}:\n"
                    f"    Code: {source_line}\n"
                    f"    Detail: {shown}"
                )

        if not error_details:
            line_number = getattr(exc, "lineno", None)

            if line_number is None:
                line_number = getattr(exc, "line_number", None)

            if line_number is not None:
                source_line = (
                    lines[line_number - 1].strip()
                    if 1 <= line_number <= len(lines)
                    else ""
                )

                error_details.append(
                    f"Error on Line {line_number}:\n"
                    f"    Code: {source_line}\n"
                    f"    Detail: {shown}"
                )

        error_message = f"Script execution error: {exc}" if not ref else f"Script execution error: {shown}"

        if error_details:
            error_message += "\n" + error_details[-1]

        return error_message

    def execute(self, source_code: Text, predefined_objects: Optional[Dict] = None, **kwargs):
        """
        Executes a python script. Objects(variables/callables) present in predefined_objects will be
        present as local variables and callables in the script. Any variable defined in the script
        will also be present in local dict which is returned as is from this method.
        """
        objects = predefined_objects or {}
        local_vars = objects.copy()
        script_timeout = kwargs.get("timeout") or DEFAULT_SCRIPT_TIMEOUT
        slot = objects.get("slot") if isinstance(objects.get("slot"), dict) else {}
        bot = slot.get("bot") or objects.get("bot")

        script_globals = dict(global_safe)
        # HTTP JSON cannot pass HOST_HELPERS. /evaluate and unsigned execute-python stay helper-free.
        if kwargs.get("host_helpers") is HOST_HELPERS:
            from kairon.shared.pyscript.shared_pyscript_utils import PyscriptSharedUtility

            script_globals['add_data'] = bind_script_args(PyscriptSharedUtility.add_data, bot=bot)
            script_globals['get_data'] = bind_script_args(PyscriptSharedUtility.get_data, bot=bot)
            script_globals['delete_data'] = bind_script_args(PyscriptSharedUtility.delete_data, bot=bot)
            script_globals['update_data'] = bind_script_args(PyscriptSharedUtility.update_data, bot=bot)
            script_globals['get_crud_metadata'] = bind_script_args(PyscriptSharedUtility.get_crud_metadata, bot=bot)
            script_globals['get_order_details'] = pin_order_owner(
                bind_script_args(PyscriptSharedUtility.get_order_details, bot=bot), objects.get("sender_id"), bot)
            sender = objects.get("sender_id")
            script_globals['get_customer_details'] = pin_sender(
                bind_script_args(PyscriptSharedUtility.get_customer_details, bot=bot), sender)
            script_globals['upsert_customer'] = pin_sender(
                bind_script_args(PyscriptSharedUtility.upsert_customer, bot=bot), sender)
            script_globals['update_order'] = pin_order_owner(
                bind_script_args(PyscriptSharedUtility.update_order, bot=bot), objects.get("sender_id"), bot)
            script_globals['update_order_status'] = pin_order_owner(
                bind_script_args(PyscriptSharedUtility.update_order_status, bot=bot), objects.get("sender_id"), bot)
            script_globals['delete_schedule_job'] = bind_script_args(PyscriptSharedUtility.delete_schedule_job, bot=bot)
            script_globals['get_db_action_data'] = bind_script_args(
                PyscriptUtility.get_db_action_data, bot=bot, predefined_objects=objects)
            script_globals['api_call'] = bind_script_args(
                PyscriptUtility.api_call, bot=bot, predefined_objects=objects)
            script_globals['send_waba_message'] = bind_script_args(
                PyscriptUtility.send_waba_message, bot=bot, predefined_objects=objects)
            script_globals['send_waba_message_bsp'] = bind_script_args(
                PyscriptUtility.send_waba_message_bsp, bot=bot, predefined_objects=objects)
            script_globals['upload_media_to_bsp'] = bind_script_args(PyscriptUtility.upload_media_to_bsp, bot=bot)
            script_globals['upload_media_to_360dialog'] = bind_script_args(
                PyscriptUtility.upload_media_to_360dialog, bot=bot)
            script_globals['get_media_content'] = bind_script_args(PyscriptUtility.get_media_content, bot=bot)
            script_globals['fetch_media_ids'] = bind_script_args(PyscriptUtility.fetch_media_ids, bot=bot)
        install_script_import_guard(script_globals)
        drop_live_requests(local_vars)

        @timeout_decorator.timeout(script_timeout, use_signals=False)
        def execute_script_with_timeout(src_code: Text, script_globals:Optional[Dict], local: Optional[Dict] = None):
            _limit_script_process(int(script_timeout))
            try:
                byte_code = compile_restricted(
                    src_code,
                    filename='<inline code>',
                    mode='exec',
                    flags=0,
                )
                exec(byte_code, script_globals, local)
                filtered_locals = self.__perform_cleanup(local_vars)
                return filtered_locals
            except Exception as e:
                ref = None if PyScriptRunner._is_script_error(e) else uuid.uuid4().hex[:12]
                # stdlib traceback: loguru's diagnose=True would print local values (script source, tokens)
                logger.error("Script execution failed (ref: {}): {}", ref, traceback.format_exc())
                error_message = PyScriptRunner._format_script_error(src_code, e, ref)
                raise AppException(error_message)

        return execute_script_with_timeout(source_code, script_globals, local_vars)

    def __perform_cleanup(self, local_vars: Dict):
        filtered_locals = {}
        for key, value in local_vars.items():
            if not isinstance(value, Callable) and not isinstance(value, ModuleType):
                if isinstance(value, datetime):
                    value = value.strftime("%m/%d/%Y, %H:%M:%S")
                elif isinstance(value, date):
                    value = value.strftime("%Y-%m-%d")
                filtered_locals[key] = value
        return filtered_locals
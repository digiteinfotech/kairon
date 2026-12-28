import sys
import json
import traceback
import os
from AccessControl.SecurityInfo import allow_module
from AccessControl.ZopeGuards import get_safe_globals
from mongoengine import connect, disconnect
from RestrictedPython import compile_restricted

from kairon import Utility
from kairon.exceptions import AppException
from kairon.shared.concurrency.actors.utils import PyscriptUtility
from kairon.shared.pyscript.shared_pyscript_utils import PyscriptSharedUtility
from kairon.shared.pyscript.callback_pyscript_utils import CallbackScriptUtility
from kairon.shared.pyscript.script_bind import bind_script_args, limit_calls, max_script_emails, reject_oversize_source
from kairon.shared.pyscript.script_limits import limit_script_process
from kairon.shared.pyscript.script_http import (
    drop_live_requests, install_script_import_guard, script_getattr, script_httpx, script_module,
)

allow_module("datetime")
allow_module("time")
allow_module("json")
allow_module("html")
allow_module("bs4")


def _cleanup_and_exit(exit_code: int):
    """
    Ensures all buffers are flushed, DB disconnected, and process exits cleanly.
    """
    try:
        disconnect()
        sys.stdout.flush()
        sys.stderr.flush()
    finally:
        os._exit(exit_code)


def main():
    exit_code = 0
    try:
        raw = sys.stdin.readline().strip()
        data = json.loads(raw)
        db_url = Utility.environment['database']["url"]
        config = Utility.mongoengine_connection(db_url)
        connect(**config)
        source_code = data.get("source_code", "")
        predefined = data.get("predefined_objects", {})
        safe_globals = data.get("safe_globals", {})
        bot = data.get("bot")

        names = safe_globals if isinstance(safe_globals, list) else []
        if isinstance(safe_globals, dict):
            names = list(safe_globals)
        allowed = {
            "add_data": bind_script_args(PyscriptSharedUtility.add_data, bot=bot),
            "get_data": bind_script_args(PyscriptSharedUtility.get_data, bot=bot),
            "delete_data": bind_script_args(PyscriptSharedUtility.delete_data, bot=bot),
            "update_data": bind_script_args(PyscriptSharedUtility.update_data, bot=bot),
            "add_data_analytics": bind_script_args(CallbackScriptUtility.add_data_analytics, bot=bot),
            "get_data_analytics": bind_script_args(CallbackScriptUtility.get_data_analytics, bot=bot),
            "mark_as_processed": bind_script_args(CallbackScriptUtility.mark_as_processed, bot=bot),
            "update_data_analytics": bind_script_args(CallbackScriptUtility.update_data_analytics, bot=bot),
            "delete_data_analytics": bind_script_args(CallbackScriptUtility.delete_data_analytics, bot=bot),
            "extract_data": bind_script_args(CallbackScriptUtility.extract_data, bot=bot),
            "process_instruction": bind_script_args(CallbackScriptUtility.process_instruction, bot=bot),
            "create_vector_collection": bind_script_args(CallbackScriptUtility.create_vector_collection, bot=bot),
            "send_email": limit_calls(bind_script_args(CallbackScriptUtility.send_email, bot=bot),
                                      max_script_emails(), "emails"),
            "srtp_time": PyscriptUtility.srtptime,
            "srtf_time": PyscriptUtility.srtftime,
            "url_parse": PyscriptUtility.url_parse_quote_plus,
            "bs4": script_module("bs4"),
            "html": script_module("html"),
            "httpx": script_httpx,
            "json": script_module("json"),
        }
        script_globals = get_safe_globals()
        script_globals["_getattr_"] = script_getattr
        for name in names:
            if name in allowed:
                script_globals[name] = allowed[name]
        install_script_import_guard(script_globals)

        local_vars = predefined.copy() if isinstance(predefined, dict) else {}
        drop_live_requests(local_vars)
        reject_oversize_source(source_code)
        byte_code = compile_restricted(source_code, filename="<inline code>", mode="exec")
        # Memory, CPU and core caps apply from here, so imports and the DB connect are not counted.
        limit_script_process(int(data.get("timeout") or 600))
        exec(byte_code, script_globals, local_vars)
        result = {
            k: v for k, v in local_vars.items()
            if not k.startswith("__") and k != "_print"
        }
        print(json.dumps({"success": True, "data": result}, default=str), flush=True)

    except Exception as e:
        exit_code = 1

        if isinstance(e, AppException):
            print(json.dumps({
                "success": False,
                "message": str(e)
            }), flush=True)
        else:
            print(json.dumps({
                "success": False,
                "error": str(e),
                "trace": traceback.format_exc()
            }), flush=True)

    finally:
        _cleanup_and_exit(exit_code)

if __name__ == "__main__":
    main()

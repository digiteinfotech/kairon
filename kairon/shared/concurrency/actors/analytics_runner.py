import json
import os
import signal
import socket
import sys
import subprocess
import threading
from types import ModuleType
from datetime import datetime, date
from typing import Dict, Optional, Text, Callable

from RestrictedPython import compile_restricted
from loguru import logger

from kairon.exceptions import AppException
from kairon.shared.constants import TriggerCondition
from kairon.shared.pyscript.script_bind import bind_script_args, limit_calls, max_script_emails, reject_oversize_source
from kairon.shared.pyscript.script_rpc import serve

ANALYTICS_TIMEOUT = 600
# Only what the worker needs to start Python. Secrets, DB urls and cloud keys stay behind in the runner.
_CHILD_ENV_KEYS = ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "PYTHONPATH", "VIRTUAL_ENV", "SYSTEM_FILE",
                   "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE")


def _child_env():
    return {k: os.environ[k] for k in _CHILD_ENV_KEYS if k in os.environ}


def _make_undumpable():
    """Same-user children cannot read /proc/<runner>/environ or memory once the runner is non-dumpable (Linux)."""
    if os.environ.get("SCRIPT_RUNNER_UNDUMPABLE", "true").lower() == "false":
        return
    try:
        import ctypes
        ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE
    except Exception as e:
        logger.warning(f"Could not make runner non-dumpable: {e}")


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
        from kairon.shared.pyscript.callback_pyscript_utils import CallbackScriptUtility
        from kairon.shared.concurrency.actors.utils import PyscriptUtility
        from kairon.shared.pyscript.shared_pyscript_utils import PyscriptSharedUtility
        from kairon.shared.analytics.analytics_pipeline_processor import AnalyticsPipelineProcessor
        predefined_objects = predefined_objects or {}

        try:
            reject_oversize_source(source_code)
            compile_restricted(source_code, filename="<inline>", mode="exec")
        except Exception as e:
            logger.exception(e)
            raise AppException(f"Validation failed: {e}")

        slot = predefined_objects.get("slot") if isinstance(predefined_objects.get("slot"), dict) else {}
        bot = slot.get("bot") or predefined_objects.get("bot")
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
            "create_vector_collection": bind_script_args(CallbackScriptUtility.create_vector_collection, bot=bot),
            "send_email": limit_calls(bind_script_args(CallbackScriptUtility.send_email, bot=bot),
                                      max_script_emails(), "emails"),
            "srtp_time": PyscriptUtility.srtptime,
            "srtf_time": PyscriptUtility.srtftime,
            "url_parse": PyscriptUtility.url_parse_quote_plus,
        }
        # Run here with bindings applied; the worker only holds proxies. bs4, html, json and httpx live in the worker.
        local_names = ["bs4", "html", "httpx", "json"]

        parent_sock, child_sock = socket.socketpair()
        input_payload = json.dumps({
            "source_code": source_code,
            "safe_globals": list(safe_objects) + local_names,
            "rpc": list(safe_objects),
            "rpc_fd": child_sock.fileno(),
            "predefined_objects":predefined_objects,
            "bot": bot,
            "timeout": ANALYTICS_TIMEOUT,
        }, default=str)
        action = predefined_objects.get("config", {})
        rpc_thread = None
        try:
            _make_undumpable()
            process = subprocess.Popen(
                [sys.executable, "-m", "kairon.shared.pyscript.analytics_worker"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
                pass_fds=[child_sock.fileno()],
                env=_child_env(),
            )
            child_sock.close()
            rpc_thread = threading.Thread(target=serve, args=(parent_sock, safe_objects), daemon=True)
            rpc_thread.start()

            try:
                stdout, stderr = process.communicate(input=input_payload, timeout=ANALYTICS_TIMEOUT)
            except subprocess.TimeoutExpired:
                # A timed-out script must not keep running: kill its whole process group and reap it.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    process.kill()
                process.communicate()
                raise AppException(f"Script timed out after {ANALYTICS_TIMEOUT} seconds")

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
        finally:
            child_sock.close()
            try:
                parent_sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            parent_sock.close()
            if rpc_thread:
                rpc_thread.join(timeout=5)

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

import sys
import json
import traceback
import os
from AccessControl.SecurityInfo import allow_module
from AccessControl.ZopeGuards import get_safe_globals
from RestrictedPython import compile_restricted

from kairon.exceptions import AppException
from kairon.shared.pyscript.script_bind import reject_oversize_source
from kairon.shared.pyscript.script_limits import limit_script_process
from kairon.shared.pyscript.script_rpc import RpcClient
from kairon.shared.pyscript.script_http import (
    drop_live_requests, install_script_import_guard, script_getattr, script_httpx, script_module,
)

# This process holds no database, LLM or SMTP access. Data, LLM and email helpers are proxies that run
# in the runner (kairon.shared.concurrency.actors.analytics_runner), with bot and user already bound.

allow_module("datetime")
allow_module("time")
allow_module("json")
allow_module("html")
allow_module("bs4")


def _cleanup_and_exit(exit_code: int):
    """
    Ensures all buffers are flushed and the process exits cleanly.
    """
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    finally:
        os._exit(exit_code)


def main():
    exit_code = 0
    rpc = None
    try:
        raw = sys.stdin.readline().strip()
        data = json.loads(raw)
        source_code = data.get("source_code", "")
        predefined = data.get("predefined_objects", {})
        safe_globals = data.get("safe_globals", {})

        names = safe_globals if isinstance(safe_globals, list) else []
        if isinstance(safe_globals, dict):
            names = list(safe_globals)
        allowed = {
            "bs4": script_module("bs4"),
            "html": script_module("html"),
            "httpx": script_httpx,
            "json": script_module("json"),
        }
        if data.get("rpc_fd") is not None:
            rpc = RpcClient(int(data["rpc_fd"]))
            allowed.update({name: rpc.proxy(name) for name in data.get("rpc", [])})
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
        # Memory, CPU and core caps apply from here, so imports are not counted.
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
        if rpc:
            rpc.close()
        _cleanup_and_exit(exit_code)

if __name__ == "__main__":
    main()

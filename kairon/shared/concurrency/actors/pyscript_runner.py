import os
from types import ModuleType
from typing import Text, Dict, Optional, Callable
from datetime import datetime, date

from ..actors.base import BaseActor
from kairon.shared.concurrency.actors.utils import PyscriptUtility
from kairon.shared.pyscript import monty_backend
from kairon.shared.pyscript.script_auth import script_request_bot
from kairon.shared.pyscript.script_bind import bind_script_args, pin_order_owner, pin_sender, reject_oversize_source

# Helpers every script gets. Tenant helpers are added per run in execute().
global_safe = {
    'srtp_time': PyscriptUtility.srtptime,
    'srtf_time': PyscriptUtility.srtftime,
    'url_parse': PyscriptUtility.url_parse_quote_plus,
}

DEFAULT_SCRIPT_TIMEOUT = int(os.environ.get("SCRIPT_TIMEOUT_SECONDS", 60))


# Identity token. True, a copied object, and a JSON field are not this object.
HOST_HELPERS = object()


class PyScriptRunner(BaseActor):

    def execute(self, source_code: Text, predefined_objects: Optional[Dict] = None, **kwargs):
        """
        Executes a python script. Objects(variables/callables) present in predefined_objects will be
        present as local variables and callables in the script. Any variable defined in the script
        will also be present in local dict which is returned as is from this method.
        """
        objects = predefined_objects or {}
        script_timeout = kwargs.get("timeout") or DEFAULT_SCRIPT_TIMEOUT
        slot = objects.get("slot") if isinstance(objects.get("slot"), dict) else {}
        bot = script_request_bot(objects) or None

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
        reject_oversize_source(source_code)
        # Helpers win over caller-supplied names of the same name.
        script_objects = {**objects, **script_globals}
        return self.__perform_cleanup(
            monty_backend.run(source_code, script_objects, script_timeout, prelude=kwargs.get("prelude", "")))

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
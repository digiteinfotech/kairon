import asyncio
import json

from datetime import datetime
from http import HTTPStatus
from typing import Text, List, Union, Dict
from urllib import parse

import httpx2

from kairon.shared.pyscript import safe_httpx
from loguru import logger
from orjson import orjson
from tiktoken import get_encoding
from urllib.parse import urljoin

from kairon import Utility
from kairon.exceptions import AppException
from kairon.shared.actions.data_objects import DatabaseAction, HttpActionConfig
from kairon.shared.actions.utils import ActionUtility
from kairon.shared.pyscript.script_http import guard_prepared_action_url
from kairon.shared.admin.processor import Sysadmin
from kairon.shared.channels.whatsapp.bsp.dialog360 import BSP360Dialog
from kairon.shared.constants import ChannelTypes
from kairon.shared.data.constant import DEFAULT_LLM, QDRANT_SUFFIX
from kairon.shared.data.data_objects import UserMediaData
from kairon.shared.models import UserMediaUploadStatus, UserMediaUploadType

_ACTION_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_MAX_ACTION_REDIRECTS = 5


def _redirect_method(method, status):
    """Match requests: 302 and 303 become GET, and 301 does so for POST."""
    if status == 303 and method != "HEAD":
        return "GET"
    if status == 302 and method != "HEAD":
        return "GET"
    if status == 301 and method == "POST":
        return "GET"
    return method


def _request_guarded_action(method, url, saved_url, headers, body):
    """Request an action URL and follow only same-host redirects.

    Each next Location is checked before the hop. A different host or a cloud
    URL raises. 301, 302, and 303 drop the body. 307 and 308 keep it.
    """
    method = (method or "GET").upper()
    followed = 0
    jar = httpx2.Cookies()
    while True:
        extra = {"cookies": jar} if jar else {}
        response = safe_httpx.request(
            method, url, headers=headers, json=body, follow_redirects=False, **extra
        )
        # Same-host hops only (guarded below), so carrying cookies is safe.
        # extract_cookies (not update) applies Set-Cookie's own semantics, so Max-Age=0 deletions remove
        # the cookie instead of leaving it alongside whatever update() would have merged in.
        jar.extract_cookies(response)
        status = response.status_code
        if status not in _ACTION_REDIRECTS:
            return response
        location = ""
        response_headers = getattr(response, "headers", None)
        if response_headers is not None:
            location = response_headers.get("Location") or ""
        location = location.strip() if isinstance(location, str) else ""
        if not location:
            return response
        if status not in (307, 308):
            body = None
        method = _redirect_method(method, status)
        url = urljoin(str(getattr(response, "url", None) or url), location)
        guard_prepared_action_url(saved_url, url)
        if followed >= _MAX_ACTION_REDIRECTS:
            raise AppException("HTTP action redirect limit exceeded")
        followed += 1


class PyscriptUtility:

    @staticmethod
    def srtptime(date_string: str, formate: str):
        return datetime.strptime(date_string, formate)

    @staticmethod
    def srtftime(date_string: datetime, formate: str):
        return date_string.strftime(formate)

    @staticmethod
    def url_parse_quote_plus(string, safe='', encoding=None, errors=None):
        return parse.quote_plus(string, safe, encoding, errors)

    @staticmethod
    def get_embedding(texts: Union[Text, List[Text]], user: str, bot: str,
                      invocation: str) -> Union[List[float], List[List[float]]]:
        """
        Get embeddings for a batch of texts using LiteLLM.

        Args:
            texts (Union[Text, List[Text]]): Text or list of texts to generate embeddings for.
            user (str): User information for embedding metadata.
            bot (str): Bot identifier for embedding metadata.
            invocation (str): Invocation identifier for embedding metadata.

        Returns:
            Union[List[float], List[List[float]]]: A single embedding or a list of embeddings.
        """
        tokenizer = get_encoding("cl100k_base")
        embedding_ctx_length = 8191

        is_single_text = isinstance(texts, str)
        if is_single_text:
            texts = [texts]

        truncated_texts = []
        for text in texts:
            tokens = tokenizer.encode(text)[:embedding_ctx_length]
            truncated_texts.append(tokenizer.decode(tokens))

        llm_secret = Sysadmin.get_llm_secret(llm_type=DEFAULT_LLM, bot=bot)

        body = {
            "text": texts,
            "user": user,
            "kwargs": {
                "truncated_texts": truncated_texts,
                "api_key": llm_secret.get("api_key"),
                "invocation": invocation,
            }
        }

        timeout = Utility.environment["llm"].get("request_timeout", 30)
        url = f"{Utility.environment['llm']['url']}/{parse.quote(bot)}/aembedding/{DEFAULT_LLM}"
        response = safe_httpx.request(
            method="POST",
            url=url,
            json=body,
            timeout=timeout,
            _kairon_internal=safe_httpx.ALLOW_INTERNAL,
        )
        logger.info(f"LLM request completed with status {response.status_code} for bot: {bot}")
        if response.status_code not in [200, 201, 202, 203, 204]:
            raise Exception(HTTPStatus(response.status_code).phrase)
        from kairon.shared.pyscript.callback_pyscript_utils import strip_platform_secrets

        http_response = strip_platform_secrets(response.json())
        if is_single_text and isinstance(http_response, list):
            return http_response[0]
        return http_response

    @staticmethod
    def perform_operation(data: dict, user: str, **kwargs):
        request = {}
        vector_db_url = Utility.environment['vector']['db']
        url = urljoin(vector_db_url, f"/collections/{kwargs.pop('collection_name')}/points/scroll")
        if "embedding_search" in data:
            user_msg = data.get("embedding_search")
            if user_msg and isinstance(user_msg, str):
                vector = PyscriptUtility.get_embedding(user_msg, user, invocation='db_action_qdrant', **kwargs)
                request['query'] = vector

        if "payload_search" in data:
            payload = data.get("payload_search")
            if payload:
                request.update(**payload)

        if request:
            request.update(**{'with_payload': True})
            if 'limit' not in request:
                request['limit'] = 10
            response = safe_httpx.post(
                url, json=request, _kairon_internal=safe_httpx.ALLOW_INTERNAL,
            )
            result = response.json()
        else:
            raise Exception('No Operation to perform')
        return result

    @staticmethod
    def get_payload(payload: List[Dict], predefined_objects: dict):
        request_payload = {}
        for item in payload:
            query_type = item.get('query_type')
            if item.get('type') == "from_slot":
                value = predefined_objects.get("slot", {}).get(item.get('value'))
            elif item.get('type') == "from_user_message":
                value = predefined_objects.get("latest_message", {}).get("text")
                if not ActionUtility.is_empty(value) and value.startswith("/"):
                    msg = next(
                        (entity["value"] for entity in predefined_objects.get("latest_message", {}).get("entities", [])
                         if entity["entity"] == "kairon_user_msg"),
                        None
                    )
                    if not ActionUtility.is_empty(msg):
                        value = msg
            else:
                value = item.get('value')

            if query_type == "payload_search":
                try:
                    if isinstance(value, str):
                        request_payload["payload_search"] = json.loads(value)
                    else:
                        request_payload["payload_search"] = value
                except json.JSONDecodeError as e:
                    logger.debug(e)
                    raise Exception(f"Error converting payload to JSON: {value}")
            else:
                if "embedding_search" not in request_payload:
                    request_payload["embedding_search"] = value
                else:
                    request_payload["embedding_search"] += f" {value}"
        return request_payload

    @staticmethod
    def get_db_action_data(action_name: str, user: str, payload_dict: dict, bot: str, predefined_objects: dict):
        database_action_config = DatabaseAction.objects(bot=bot, name=action_name,
                                                        status=True).get().to_mongo().to_dict()
        collection_name = f"{bot}_{database_action_config['collection']}{QDRANT_SUFFIX}"
        payload = database_action_config["payload"]
        query_type = payload[0]["query_type"]
        data = {query_type: payload_dict} if payload_dict else PyscriptUtility.get_payload(payload, predefined_objects)
        response = PyscriptUtility.perform_operation(data, user=user, bot=bot, collection_name=collection_name)
        return response

    @staticmethod
    def api_call(action_name: str, user: str, payload: dict, headers: dict, bot: str, predefined_objects: dict):
        http_action_config = HttpActionConfig.objects.get(bot=bot,
                                                          action_name=action_name, status=True).to_mongo().to_dict()
        request_method = http_action_config['request_method']
        saved_url = http_action_config['http_url']
        request_body = payload
        http_url = ActionUtility.prepare_url(http_url=saved_url, tracker_data=predefined_objects)
        guard_prepared_action_url(saved_url, http_url)
        headers = headers if headers else ActionUtility.prepare_request(predefined_objects,
                                                                        http_action_config.get('headers'), bot)

        http_response = _request_guarded_action(
            request_method, http_url, saved_url, headers, request_body
        )
        if http_response.status_code != 200:
            response = http_response.text
            raise Exception(response)
        else:
            response = http_response.json()
            logger.info(response)

        return response

    @staticmethod
    def send_waba_message(payload: dict, key: Text, bot: str, predefined_objects: dict):
        waba_url = "https://waba-v2.360dialog.io/messages"
        headers = {"D360-API-KEY": key, "Content-TYpe": "application/json"}
        return safe_httpx.post(url=waba_url, headers=headers, data=orjson.dumps(payload)).json

    @staticmethod
    def send_waba_message_bsp(payload: dict, bot: str, predefined_objects: dict):
        from mongoengine import DoesNotExist
        from kairon.shared.channels.whatsapp.bsp.factory import BusinessServiceProviderFactory
        from kairon.shared.chat.processor import ChatDataProcessor

        try:
            channel = ChatDataProcessor.get_channel_config(ChannelTypes.WHATSAPP.value, bot, mask_characters=False)
        except DoesNotExist:
            channel = {}
        config = channel.get("config", {})
        if not config.get("bsp_type"):
            raise AppException(f"BSP channel config not found for bot: {bot}")
        bsp_class = BusinessServiceProviderFactory.get_instance(config["bsp_type"])
        return bsp_class.send_waba_message_bsp(payload, config)

    @staticmethod
    def upload_media_to_bsp(bot: str, bsp_type: str, media_id: str):
        from kairon.shared.channels.whatsapp.bsp.factory import BusinessServiceProviderFactory
        bsp_class = BusinessServiceProviderFactory.get_instance(bsp_type)
        return asyncio.run(bsp_class.upload_media(bot, bsp_type, media_id))

    @staticmethod
    def upload_media_to_360dialog(bot: str, bsp_type: str, media_id: str):
        external_media_id = asyncio.run(BSP360Dialog.upload_media(bot, bsp_type, media_id))
        return external_media_id

    @staticmethod
    async def get_media_content_bytes(bot: str, bsp_type: str, media_id: str):
        """
        Returns the PDF bytes from media ID.
        """
        from mongoengine import DoesNotExist
        from kairon.shared.chat.processor import ChatDataProcessor
        from kairon.shared.chat.user_media import UserMedia

        connector_type = "whatsapp"
        try:
            UserMediaData.objects.get(media_id=media_id, bot=bot)
        except DoesNotExist:
            raise AppException(f"UserMediaData not found for media_id: {media_id}")

        channel_config = ChatDataProcessor.get_channel_config(connector_type, bot, mask_characters=False)

        if not channel_config or "config" not in channel_config or channel_config.get("config").get(
                "bsp_type") != bsp_type:
            raise AppException(
                f"Channel config not found for bot: {bot}, connector_type: {connector_type}, bsp_type: {bsp_type}")

        access_token = channel_config.get("config").get("api_key")
        if not access_token:
            raise AppException("API key (access token) not found in channel config")

        try:
            file_stream, _, _ = await UserMedia.get_media_content_buffer(media_id, bot=bot)

            if not file_stream:
                raise AppException("File stream not found")

            file_stream.seek(0)
            media_bytes = file_stream.read()

            return media_bytes

        except Exception as e:
            raise e

    @staticmethod
    def get_media_content(bot: str, bsp_type: str, media_id: str):
        media_bytes = asyncio.run(PyscriptUtility.get_media_content_bytes(bot, bsp_type, media_id))
        return media_bytes

    @staticmethod
    def fetch_media_ids(bot: str):
        try:
            media_data = UserMediaData.objects(
                bot = bot,
                upload_status = UserMediaUploadStatus.completed.value,
                media_id__ne = "",
                upload_type__in = [UserMediaUploadType.user_uploaded.value, UserMediaUploadType.system_uploaded.value]
            ).only("filename", "media_id")

            if not media_data:
                return []

            return [{"filename": doc.filename, "media_id": doc.media_id} for doc in media_data]

        except Exception as e:
            raise AppException(f"Error while fetching media ids for bot '{bot}': {str(e)}")
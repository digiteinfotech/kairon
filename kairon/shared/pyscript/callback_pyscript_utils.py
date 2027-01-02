import pickle
import urllib.parse
from string import Formatter
from calendar import timegm
from datetime import datetime, date
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from smtplib import SMTP
from typing import Text, Dict, Callable, List
import base64
from apscheduler.triggers.date import DateTrigger
from apscheduler.util import obj_to_ref, astimezone
from kairon.shared.request_context import get_request_id, REQUEST_ID_HEADER
from mongoengine import DoesNotExist
from pymongo import MongoClient
from tzlocal import get_localzone
from uuid6 import uuid7
from loguru import logger
from kairon import Utility
from kairon.events.executors.factory import ExecutorFactory
from kairon.exceptions import AppException
from kairon.shared.actions.data_objects import EmailActionConfig
from kairon.shared.actions.utils import ActionUtility
from bson import Binary
from types import ModuleType
from httpx import Response
import httpx2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from kairon.shared.callback.data_objects import CallbackConfig, CallbackData
import json as jsond

from kairon.shared.pyscript import safe_httpx
from kairon.shared.chat.user_media import UserMedia
from kairon.shared.cognition.data_objects import AnalyticsCollectionData
from kairon.events.job_owner import record_job_owner, drop_job_owner, OWNER_COLLECTION
from kairon.shared.pyscript.script_auth import event_auth_headers
from kairon.shared.pyscript.script_bind import (
    MAX_ANALYTICS_RECORDS,
    QUERY_MAX_MS,
    MAX_ANALYTICS_RECORD_CHARS,
    max_pending_jobs,
    reject_dollar_keys,
    reject_line_breaks,
    reject_unsafe_collection_name,
    reject_script_filter,
    strip_endpoint_keys,
    reject_unsafe_event_id,
    reject_unsafe_llm_type,
    reject_unsafe_input_source,
    reject_unsafe_model_id,
)
from urllib.parse import urljoin

_PLATFORM_SECRET_KEYS = frozenset({"api_key", "llama_parser_api_key"})


def strip_platform_secrets(value):
    """Drop host credentials a script must not read back from an LLM response."""
    if isinstance(value, dict):
        return {
            key: strip_platform_secrets(item)
            for key, item in value.items()
            if key not in _PLATFORM_SECRET_KEYS
        }
    if isinstance(value, list):
        return [strip_platform_secrets(item) for item in value]
    return value


class CallbackScriptUtility:

    @staticmethod
    def generate_id():
        return uuid7().hex


    @staticmethod
    def datetime_to_utc_timestamp(timeval):
        """
        Converts a datetime instance to a timestamp.

        :type timeval: datetime
        :rtype: float

        """
        if timeval is not None:
            return timegm(timeval.utctimetuple()) + timeval.microsecond / 1000000


    @staticmethod
    def add_schedule_job(schedule_action: Text, date_time: datetime, data: Dict, timezone: Text, _id: Text = None,
                         bot: Text = None, kwargs=None, sender_id: Text = None, channel: Text = None):
        if not bot:
            raise AppException("Missing bot id")
        if kwargs:
            raise AppException("'kwargs' is not allowed in callback scripts")
        if not isinstance(data, (dict, type(None))):
            raise AppException("'data' must be a dict")

        supplied_id = bool(_id)
        if not _id:
            _id = uuid7().hex
        reject_unsafe_event_id(_id)

        if not data:
            data = {}

        data = dict(data)
        data['bot'] = bot
        data['event'] = _id
        # Child runs keep the caller's identity. Without one on the event the script supplies it.
        if sender_id:
            data['sender_id'] = sender_id
        if channel:
            data['channel'] = channel

        callback_config = CallbackConfig.get_entry(bot=bot, name=schedule_action)

        script = callback_config.get('pyscript_code')

        func = obj_to_ref(ExecutorFactory.get_executor_for_data(data).execute_task)

        schedule_data = {
            'source_code': script,
            'predefined_objects': data
        }

        args = (func, "scheduler_evaluator", schedule_data,)
        kwargs = {'task_type': "Callback"} if kwargs is None else {**kwargs, 'task_type': "Callback"}
        trigger = DateTrigger(run_date=date_time, timezone=timezone)

        next_run_time = trigger.get_next_fire_time(None, datetime.now(astimezone(timezone) or get_localzone()))

        job_kwargs = {
            'version': 1,
            'trigger': trigger,
            'executor': "default",
            'func': func,
            'args': tuple(args) if args is not None else (),
            'kwargs': kwargs,
            'id': _id,
            'name': "execute_task",
            'misfire_grace_time': 7200,
            'coalesce': True,
            'next_run_time': next_run_time,
            'max_instances': 1,
        }

        # Not logging job_kwargs: args carry the full script source.
        logger.info("Scheduling callback job {} for bot {}", _id, bot)

        client = MongoClient(Utility.environment['database']['url'])
        events_db_name = Utility.environment["events"]["queue"]["name"]
        events_db = client.get_database(events_db_name)
        scheduler_collection = Utility.environment["events"]["scheduler"]["collection"]
        job_store_name = events_db.get_collection(scheduler_collection)
        # ponytail: count-then-insert, concurrent adds can pass the cap by a few.
        # Join owners to live jobs in Mongo; finished jobs' owner rows fall out of the count.
        pending = next(events_db.get_collection(OWNER_COLLECTION).aggregate([
            {"$match": {"bot": bot}},
            {"$lookup": {"from": scheduler_collection, "localField": "_id", "foreignField": "_id", "as": "j"}},
            {"$match": {"j.0": {"$exists": True}}},
            {"$count": "n"},
        ]), {}).get("n", 0)
        if pending >= max_pending_jobs():
            raise AppException("Too many pending scheduled jobs for this bot")
        event_server = Utility.environment['events']['server_url']

        # A script picks _id: it must not name an existing job, or the rollback below would orphan it.
        if supplied_id and job_store_name.find_one({"_id": _id}, {"_id": 1}):
            raise AppException("Job id is already in use")
        # Owner first: an owner row without a job is harmless, a job without an owner can't be cancelled.
        record_job_owner(events_db, _id, bot)
        try:
            job_store_name.insert_one({
                '_id': _id,
                'next_run_time': CallbackScriptUtility.datetime_to_utc_timestamp(next_run_time),
                'job_state': Binary(pickle.dumps(job_kwargs, pickle.HIGHEST_PROTOCOL))
            })
        except Exception:
            drop_job_owner(events_db, _id)
            raise

        http_response = ActionUtility.execute_http_request(
            f"{event_server}/api/events/dispatch/{_id}",
            "GET",
            headers=event_auth_headers())

        if not http_response.get("success"):
            raise AppException(http_response)
        else:
            logger.info(http_response)

    @staticmethod
    def trigger_email(
                email: List[str],
                subject: str,
                body: str,
                smtp_url: str,
                smtp_port: int,
                sender_email: str,
                smtp_password: str,
                smtp_userid: str = None,
                tls: bool = False,
                content_type="html",
        ):
            """
            This is a sync email trigger.
            Sends an email to the mail id of the recipient

            :param smtp_userid:
            :param sender_email:
            :param tls:
            :param smtp_port:
            :param smtp_url:
            :param email: the mail id of the recipient
            :param smtp_password:
            :param subject: the subject of the mail
            :param body: the body of the mail
            :param content_type: "plain" or "html" content
            :return: None
            """
            smtp = None
            try:
                smtp = SMTP(smtp_url, port=smtp_port, timeout=10)
                smtp.connect(smtp_url, smtp_port)
                if tls:
                    smtp.starttls()
                smtp.login(smtp_userid if smtp_userid else sender_email, smtp_password)

                from_addr = sender_email
                mime_body = MIMEText(body, content_type)
                msg = MIMEMultipart("alternative")
                msg["Subject"] = subject
                msg["From"] = from_addr
                msg["To"] = ",".join(email)
                msg.attach(mime_body)

                smtp.sendmail(from_addr, email, msg.as_string())

            except Exception as e:
                print(f"Failed to send email: {e}")
                raise
            finally:
                if smtp:
                    try:
                        smtp.quit()
                    except Exception as quit_error:
                        print(f"Failed to quit SMTP connection cleanly: {quit_error}")


    @staticmethod
    def send_email(email_action: Text,
                   from_email: Text,
                   to_email: Text,
                   subject:  Text,
                   body: Text,
                   bot: Text):
        if not bot:
            raise AppException("Missing bot id")
        for label, value in (("from_email", from_email), ("to_email", to_email), ("subject", subject)):
            reject_line_breaks(value, label)
        if "," in to_email or ";" in to_email:
            raise AppException("Only one recipient is allowed")

        email_action_config = EmailActionConfig.objects(bot=bot, action_name=email_action).first()
        if not email_action_config:
            raise AppException(f"Email action '{email_action}' not configured for bot {bot}")
        action_config = email_action_config.to_mongo().to_dict()

        smtp_password = action_config.get('smtp_password').get("value")
        smtp_userid = action_config.get('smtp_userid').get("value")

        CallbackScriptUtility.trigger_email(
            email=[to_email],
            subject=subject,
            body=body,
            smtp_url=action_config['smtp_url'],
            smtp_port=action_config['smtp_port'],
            sender_email=from_email,
            smtp_password=smtp_password,
            smtp_userid=smtp_userid,
            tls=action_config['tls']
        )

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
    def decrypt_request(request_body, private_key_pem):
        try:
            encrypted_data_b64 = request_body.get("encrypted_flow_data")
            encrypted_aes_key_b64 = request_body.get("encrypted_aes_key")
            iv_b64 = request_body.get("initial_vector")

            if not (encrypted_data_b64 and encrypted_aes_key_b64 and iv_b64):
                raise ValueError("Missing required encrypted data fields")

            # Decode base64 inputs
            encrypted_aes_key = base64.b64decode(encrypted_aes_key_b64)
            encrypted_data = base64.b64decode(encrypted_data_b64)
            iv = base64.b64decode(iv_b64)[:16]  # Ensure IV is exactly 16 bytes

            private_key = load_pem_private_key(private_key_pem.encode(), password=None)

            # Decrypt AES key using RSA and OAEP padding
            aes_key = private_key.decrypt(
                encrypted_aes_key,
                asym_padding.OAEP(
                    mgf=asym_padding.MGF1(algorithm=hashes.SHA256()),
                    algorithm=hashes.SHA256(),
                    label=None,
                ),
            )

            if len(aes_key) not in (16, 24, 32):
                raise ValueError(f"Invalid AES key size: {len(aes_key)} bytes")

            # Extract GCM tag (last 16 bytes)
            encrypted_body = encrypted_data[:-16]
            tag = encrypted_data[-16:]

            # Decrypt AES-GCM
            cipher = Cipher(algorithms.AES(aes_key), modes.GCM(iv, tag))
            decryptor = cipher.decryptor()
            decrypted_bytes = decryptor.update(encrypted_body) + decryptor.finalize()
            decrypted_data = jsond.loads(decrypted_bytes.decode("utf-8"))

            response_dict = {
                "decryptedBody": decrypted_data,
                "aesKeyBuffer": aes_key,
                "initialVectorBuffer": iv,
            }

            return response_dict

        except Exception as e:
            raise Exception(f"decryption failed-{str(e)}")


    @staticmethod
    def encrypt_response(response_body, aes_key_buffer, initial_vector_buffer):
        try:
            if aes_key_buffer is None:
                raise ValueError("AES key cannot be None")

            if initial_vector_buffer is None:
                raise ValueError("Initialization vector (IV) cannot be None")

            # Flip the IV
            flipped_iv = bytes(byte ^ 0xFF for byte in initial_vector_buffer)

            # Encrypt using AES-GCM
            encryptor = Cipher(algorithms.AES(aes_key_buffer), modes.GCM(flipped_iv)).encryptor()
            encrypted_bytes = encryptor.update(jsond.dumps(response_body).encode("utf-8")) + encryptor.finalize()
            encrypted_data_with_tag = encrypted_bytes + encryptor.tag

            # Encode result as base64
            encoded_data = base64.b64encode(encrypted_data_with_tag).decode("utf-8")
            return encoded_data
        except Exception as e:
            raise Exception(f"encryption failed-{str(e)}")


    @staticmethod
    def create_callback(callback_name: str, metadata: dict, bot: str, sender_id: str, channel: str,
                        name: str = None):
        if not callback_name:
            raise AppException("'callback name' must be provided and cannot be empty")

        if not name:
            name=callback_name
        callback_url, identifier, standalone = CallbackData.create_entry(
            name=name,
            callback_config_name=callback_name,
            bot=bot,
            sender_id=sender_id,
            channel=channel,
            metadata=metadata,
        )
        if standalone:
            return identifier
        else:
            return callback_url

    @staticmethod
    def save_as_pdf(text: str, bot: str, sender_id:str):
        try:
            _, media_id = UserMedia.save_markdown_as_pdf(
                bot=bot,
                sender_id=sender_id,
                text=text,
                filepath="report.pdf"
            )
            return media_id
        except Exception as e:
            raise Exception(f"encryption failed-{str(e)}")

    @staticmethod
    def get_data_analytics(collection_name: str, data_filters:dict, bot: str):
        if not bot:
            raise Exception("Missing bot id")

        normalized_name = collection_name.lower()
        match_filter = {
            "bot": bot,
            "collection_name": normalized_name
        }

        if data_filters:
            reject_script_filter(data_filters, ("bot", "collection_name"))
            match_filter.update(data_filters)
        match_filter["bot"] = bot
        match_filter["collection_name"] = normalized_name
        cursor = AnalyticsCollectionData._get_collection().aggregate([
            {"$match": match_filter},
            {"$project": {
                "_id": {"$toString": "$_id"},
                "collection_name": 1,
                "received_at": {
                "$dateToString": {
                    "format": "%Y-%m-%dT%H:%M:%S.%LZ",
                    "date": "$received_at"
                    }
                },
                "source": 1,
                "is_data_processed": 1,
                "data": 1
            }}
        ], maxTimeMS=QUERY_MAX_MS)

        return {"data": list(cursor)}

    @staticmethod
    def add_data_analytics(user: str, payload, bot: str = None):
        if not bot:
            raise Exception("Missing bot id")

        if not isinstance(payload, list):
            raise Exception("Payload must be a list of dicts")

        if len(payload) > MAX_ANALYTICS_RECORDS:
            raise AppException(f"At most {MAX_ANALYTICS_RECORDS} records are allowed per call")

        from kairon.shared.pyscript.shared_pyscript_utils import PyscriptSharedUtility
        docs = []

        for item in payload:
            if not isinstance(item, dict):
                raise AppException("Each record must be a dict")
            name = item.get("collection_name")
            if not isinstance(name, str) or not name.strip():
                raise AppException("collection_name must be a non-empty string")
            if not isinstance(item.get("source", ""), str):
                raise AppException("source must be a string")
            reject_dollar_keys(item.get("data"))
            if len(str(item.get("data"))) > MAX_ANALYTICS_RECORD_CHARS:
                raise AppException("Record is too large")
            received_at = item.get("received_at")
            if received_at is not None and not isinstance(received_at, datetime):
                received_at = PyscriptSharedUtility.ensure_datetime(received_at)
            docs.append({
                "bot": bot,
                "user": user,
                "collection_name": item.get("collection_name", "").lower().strip(),
                "data": item.get("data"),
                "source": item.get("source", ""),
                "received_at": received_at or datetime.utcnow(),
                "is_data_processed": False
            })

        AnalyticsCollectionData._get_collection().insert_many(docs)

        return {
            "message": "Records saved!"
        }

    @staticmethod
    def mark_as_processed(user: str, collection_name: str, bot: str = None):
        if not bot:
            raise Exception("Missing bot id")

        collection_name = collection_name.lower().strip()

        result = AnalyticsCollectionData.objects(
            bot=bot,
            collection_name=collection_name
        ).update(
            set__user=user,
            set__is_data_processed=True,
            multi=True
        )

        if result == 0:
            raise AppException("No records found for given bot and collection_name")

        return {
            "message": "Records updated!"
        }

    @staticmethod
    def delete_data_analytics(collection_id: str, bot: Text = None):
        if not bot:
            raise Exception("Missing bot id")

        try:
            AnalyticsCollectionData.objects(bot=bot, id=collection_id).delete()
        except DoesNotExist:
            raise AppException("Analytics Collection Data does not exists!")

        return {
            "message": f"Analytics Collection with ID {collection_id} has been successfully deleted.",
            "data": {"_id": collection_id}
        }

    @staticmethod
    def update_data_analytics(collection_id: str, user: str, payload: dict, bot: str = None):
        if not bot:
            raise Exception("Missing bot id")

        collection_name = payload.get("collection_name")
        data = payload.get("data", {})
        reject_dollar_keys(data)
        received_at=payload.get("received_at", datetime.utcnow())
        source=payload.get("source", "")
        is_data_processed=payload.get("is_data_processed", False)

        try:
            collection_obj = AnalyticsCollectionData.objects(bot=bot, id=collection_id, collection_name=collection_name).get()
            filtered_data = {
                k: v for k, v in data.items()
            }

            collection_obj.data.update(filtered_data)
            collection_obj.collection_name = collection_name
            collection_obj.user = user
            collection_obj.received_at = received_at
            collection_obj.source=source
            collection_obj.is_data_processed=is_data_processed
            collection_obj.save()
        except DoesNotExist:
            raise AppException("Analytics Collection Data with given id and collection_name not found!")

        return {
            "message": "Record updated!",
            "data": {"_id": collection_id}
        }

    @staticmethod
    def extract_data(input_source: str,
                     prompt: str = None,
                     result_type: str="markdown",
                     llm_type: str = "openrouter",
                     high_res_ocr: bool = False,
                     language: str = "en",
                     bot: str = None,
                     user: str = None):
        reject_unsafe_llm_type(llm_type)
        reject_unsafe_input_source(input_source)

        llm_server_url = Utility.environment['llm']['url']
        bot_path = urllib.parse.quote(bot, safe="") if isinstance(bot, str) else bot

        payload = {
            "input_source": input_source,
            "llama_parser_api_key": Utility.environment['llama_parse']['key'],
            "result_type": result_type,
            "high_res_ocr": high_res_ocr,
            "language": language,
            "parsing_instruction": prompt,
            "user": user,
            "llm_type": llm_type
        }

        response = safe_httpx.post(
            f"{llm_server_url}/{bot_path}/parse/{llm_type}",
            json=payload,
            _kairon_internal=safe_httpx.ALLOW_INTERNAL,
            timeout=600,  # OCR parsing is slow
        )

        if response.status_code != 200:
            raise Exception(response.text)

        response = response.json()

        if not response.get("success"):
            raise Exception(response)

        result = response.get("data") or {}

        return strip_platform_secrets({
            "full_text": result.get("full_text"),
            "extracted_data": result.get("extracted_data")
        })


    @staticmethod
    def get_embedding(text, user, llm_type, bot, model="text-embedding-3-large", invocation="callback",
                     require_faq=True):
        """Embed text. The LLM secret is fetched here on the host; scripts never pass or see an api_key."""
        from kairon.shared.admin.processor import Sysadmin
        reject_unsafe_llm_type(llm_type)
        reject_unsafe_model_id(model)
        if require_faq:
            ActionUtility.validate_faq_enabled(bot)
        kwargs = {"invocation": invocation, "model": model}
        api_key = Sysadmin.get_llm_secret(llm_type, bot).get("api_key")
        if api_key:
            kwargs["api_key"] = api_key
        bot_path = urllib.parse.quote(bot, safe="") if isinstance(bot, str) else bot
        response = safe_httpx.request(method="POST",
                                      url=f"{Utility.environment['llm']['url']}/{bot_path}/aembedding/{llm_type}",
                                      json={"text": text, "user": user, "kwargs": kwargs},
                                      _kairon_internal=safe_httpx.ALLOW_INTERNAL)
        response.raise_for_status()
        return strip_platform_secrets(response.json())

    @staticmethod
    def process_instruction(data_list, prompt, operation_type, model_id, llm_type: str = "openrouter",
                            bot: str = None, user: str = None):
        """Kept for existing analytics scripts. The LLM secret stays on the host."""
        reject_unsafe_llm_type(llm_type)
        reject_unsafe_model_id(model_id)
        if operation_type == "embedding":
            embeddings = CallbackScriptUtility.get_embedding(data_list, user, llm_type, bot, model=model_id,
                                                             invocation="analytics", require_faq=False)
            return {"embeddings": embeddings}

        # str.format on a script-supplied template can reach attributes or pad to gigabytes.
        if any(field not in (None, "document") or spec or conversion
               for _, field, spec, conversion in Formatter().parse(prompt)):
            raise AppException("Prompt may only use the {document} placeholder")
        bot_path = urllib.parse.quote(bot, safe="") if isinstance(bot, str) else bot
        response = safe_httpx.post(
            f"{Utility.environment['llm']['url']}/{bot_path}/completion/{llm_type}",
            json={"user": user, "hyperparameters": {"temperature": 0, "model": model_id},
                  "messages": [{"role": "user", "content": prompt.format(document=data_list[0])}]},
            _kairon_internal=safe_httpx.ALLOW_INTERNAL,
            timeout=600,
        )
        response.raise_for_status()
        return strip_platform_secrets(response.json()["formatted_response"])

    @staticmethod
    def create_vector_collection(collection_name, model_id: str, user: str,
                                 overwrite: bool = False, metadata: list = None, bot: str = None):
        reject_unsafe_collection_name(collection_name)
        from kairon.shared.cognition.data_objects import CognitionSchema, ColumnMetadata, SchemaMetadata

        db_url = Utility.environment['vector']['db'].rstrip('/')

        bot_settings = ActionUtility.get_bot_settings(bot=bot)
        if not bot_settings.get("llm_settings", {}).get("enable_faq", False):
            raise AppException("LLM is disabled, please enable it")

        knowledge_vault_name = collection_name
        collection_name = f"{bot}_{collection_name}_faq_embd"
        schema = {
            "metadata": metadata,
            "collection_name": knowledge_vault_name
        }

        col_url = f"{db_url}/collections/{urllib.parse.quote(collection_name, safe='')}"

        def _qdrant(method, url, **kw):
            resp = safe_httpx.request(method=method, url=url, _kairon_internal=safe_httpx.ALLOW_INTERNAL, **kw)
            resp.raise_for_status()
            return resp

        collections = _qdrant("GET", f"{db_url}/collections").json()["result"]["collections"]
        exists = any(c["name"] == collection_name for c in collections)
        embeddings = CallbackScriptUtility.get_embedding(["This is a text to get embedding size"], "admin",
                                                         "openrouter", bot, model=model_id)
        emb_size = len(embeddings[0])
        vector_config = {"size": emb_size, "distance": "Cosine"}
        if exists and overwrite:
            _qdrant("DELETE", col_url)
            exist = CognitionSchema.objects(bot=bot, collection_name=knowledge_vault_name).first()
            if exist:
                exist.delete()

        if not exists or overwrite:
            _qdrant("PUT", col_url, json={"vectors": vector_config})
            metadata_obj = CognitionSchema(bot=bot, user=user)
            metadata_obj.metadata = [ColumnMetadata(**meta) for meta in schema.get("metadata") or []]
            metadata_obj.collection_name = schema.get("collection_name")
            metadata_obj.schema_metadata = SchemaMetadata(
                training_needed = False,
                provider = "openrouter",
                model_id = model_id,
                size = emb_size,
                IsVisible = True
            )
            metadata_obj.save()
        else:
            return {
                "message": "collection already exists"
            }

        return {
            "message": "collection created successfully"
        }

    @staticmethod
    def openai_chat(payload: dict, bot: str = None):
        """Chat completion against OpenAI. The key is fetched here from the platform LLM secrets; scripts never pass or see it."""
        from kairon.shared.admin.processor import Sysadmin
        ActionUtility.validate_faq_enabled(bot)
        if not isinstance(payload, dict) or payload.get("stream"):
            raise AppException("Invalid OpenAI request")
        reject_unsafe_model_id(payload.get("model"))
        secret = Sysadmin.get_llm_secret("openai", bot)
        if not secret.get("api_key"):
            raise AppException("LLM secret for 'openai' is not configured!")
        base = (secret.get("api_base_url") or "https://api.openai.com/v1").rstrip("/")
        response = safe_httpx.post(f"{base}/chat/completions", json=payload,
                                   headers={"Authorization": f"Bearer {secret['api_key']}"}, timeout=60)
        if not response.is_success:
            raise AppException(f"OpenAI API error {response.status_code}")
        return response.json()

    @staticmethod
    def upsert_embedding(collection_name, new_vector, new_payload, bot,
                         point_id=None, delete_filter=None, delete_first=False):
        """
        delete_filter: {key: value} - find existing point id, delete matches, upsert under the same id.
        delete_first: delete by point_id first, then upsert. Neither: plain upsert (new uuid if no point_id).
        """
        import uuid
        if collection_name:
            reject_unsafe_collection_name(collection_name)
        suffix = "_faq_embd"
        name = f"{bot}_{collection_name}{suffix}" if collection_name else f"{bot}{suffix}"
        base = f"{Utility.environment['vector']['db'].rstrip('/')}/collections/{urllib.parse.quote(name, safe='')}/points"

        vector_key = Utility.environment['vector'].get('key')
        headers = {"api-key": vector_key} if vector_key else {}

        def _qdrant(method, url, **kw):
            return safe_httpx.request(method=method, url=url, headers=headers,
                                      _kairon_internal=safe_httpx.ALLOW_INTERNAL, **kw)

        stale_ids = []
        if delete_filter:
            flt = {"must": [{"key": k, "match": {"value": v}} for k, v in delete_filter.items()]}
            scroll = _qdrant("POST", f"{base}/scroll",
                             json={"filter": flt, "limit": 10_000, "with_payload": False, "with_vector": False})
            if not scroll.is_success:
                raise Exception(f"Unable to look up existing points: {scroll.text}")
            points = scroll.json().get("result", {}).get("points", [])
            if points:
                # Reuse the first match's id; the rest are deleted only once the write below succeeds,
                # so a failed upsert never leaves the collection with the old points gone and nothing new.
                point_id = points[0]["id"]
                stale_ids = [p["id"] for p in points[1:]]
        elif delete_first and point_id:
            resp = _qdrant("POST", f"{base}/delete", json={"points": [point_id]})
            if not resp.is_success:
                logger.warning(f"Qdrant delete point {point_id} failed: {resp.text}")

        point_id = point_id or str(uuid.uuid4())
        resp = _qdrant("PUT", base, json={"points": [{"id": point_id, "vector": new_vector, "payload": new_payload}]})
        if not resp.is_success:
            raise Exception(f"Unable to upsert embedding: {resp.text}")

        if stale_ids:
            resp = _qdrant("POST", f"{base}/delete", json={"points": stale_ids})
            if not resp.is_success:
                raise Exception(f"Upserted {point_id} but failed to delete stale points {stale_ids}: {resp.text}")

        return point_id

    @staticmethod
    def invoke_agentic_flow(
            flow_name: str,
            token: str,
            bot: str = None,
            sender_id: str = None,
            slot_vals: Dict = None,
            channel=None
    ):
        if not flow_name:
            raise AppException("Agentic flow name is required")

        agent_url = Utility.environment["model"]["agent"].get("url")

        response = Utility.http_request(
            "post",
            urljoin(agent_url, f"/api/bot/{bot}/exec/flow"),
            token,
            sender_id,
            json_dict={
                "name": flow_name,
                "slot_vals": slot_vals or {},
                "sender_id": sender_id
            }
        )

        result = jsond.loads(response)
        return result

    @staticmethod
    def get_decision(llm_type: str, body: dict, bot: str = None):
        reject_unsafe_llm_type(llm_type)
        ActionUtility.validate_faq_enabled(bot)
        payload = {
            "decision_request": body.get("decision_request"),
            "user": body.get("user"),
            "invocation": body.get("invocation") or {}
        }

        rid = get_request_id()
        headers = {REQUEST_ID_HEADER: rid} if rid else None

        timeout = Utility.environment["llm"].get("request_timeout", 30)

        response = safe_httpx.post(
            url=(
                f"{Utility.environment['llm']['url']}/"
                f"{urllib.parse.quote(bot)}/"
                f"decision/{llm_type}"
            ),
            json=payload,
            headers=headers,
            timeout=timeout,
            _kairon_internal=safe_httpx.ALLOW_INTERNAL,
        )
        logger.info("completed")

        response.raise_for_status()

        return response.json()

    @staticmethod
    def set_store_branch_status(branch_id: str, status: bool, bot: str = None):
        from kairon.shared.data.data_objects import StorePageMetadata

        if not bot:
            raise AppException("Missing bot id")
        if branch_id is None or (isinstance(branch_id, str) and not branch_id.strip()):
            raise AppException("branch_id is required")
        if not isinstance(status, bool):
            raise AppException("status must be a boolean")

        result = StorePageMetadata._get_collection().update_one(
            {"bot": bot, "config.branches.id": branch_id},
            {"$set": {"config.branches.$.status": status,
                      "timestamp": datetime.utcnow()}},
        )
        if result.matched_count == 0:
            if not StorePageMetadata.objects(bot=bot).first():
                raise AppException("Store page metadata not found for this bot.")
            raise AppException(f"Branch '{branch_id}' not found in store page metadata for this bot.")

        return f"Status updated for branch {branch_id}"

    @staticmethod
    def get_completion(llm_type: str, body: dict, bot: str = None):
        reject_unsafe_llm_type(llm_type)
        ActionUtility.validate_faq_enabled(bot)
        rid = get_request_id()
        headers = {REQUEST_ID_HEADER: rid} if rid else None

        timeout = Utility.environment["llm"].get("request_timeout", 30)

        response = safe_httpx.post(
            url=(
                f"{Utility.environment['llm']['url']}/"
                f"{urllib.parse.quote(bot)}/"
                f"completion/{llm_type}"
            ),
            json=strip_endpoint_keys(body),
            headers=headers,
            timeout=timeout,
            _kairon_internal=safe_httpx.ALLOW_INTERNAL,
        )
        logger.info("completed")

        response.raise_for_status()

        return response.json()

    @staticmethod
    def get_transcription(llm_type: str, body: dict, bot: str = None):
        reject_unsafe_llm_type(llm_type)
        ActionUtility.validate_faq_enabled(bot)
        payload = {
            "transcription_request": body.get("transcription_request"),
            "user": body.get("user"),
            "invocation": body.get("invocation") or {}
        }

        rid = get_request_id()
        headers = {REQUEST_ID_HEADER: rid} if rid else None

        timeout = Utility.environment["llm"].get("request_timeout", 30)

        response = safe_httpx.post(
            url=(
                f"{Utility.environment['llm']['url']}/"
                f"{urllib.parse.quote(bot)}/"
                f"transcription/{llm_type}"
            ),
            json=payload,
            headers=headers,
            timeout=timeout,
            _kairon_internal=safe_httpx.ALLOW_INTERNAL,
        )
        logger.info("completed")

        response.raise_for_status()

        return response.json()

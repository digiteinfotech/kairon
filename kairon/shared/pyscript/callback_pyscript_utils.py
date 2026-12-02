import pickle
import urllib.parse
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
from requests import Response
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from kairon.shared.callback.data_objects import CallbackConfig, CallbackData
import json as jsond

import requests
from kairon.shared.chat.user_media import UserMedia
from kairon.shared.cognition.data_objects import AnalyticsCollectionData
from urllib.parse import urljoin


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
                         bot: Text = None, kwargs=None):
        if not bot:
            raise AppException("Missing bot id")

        if not _id:
            _id = uuid7().hex

        if not data:
            data = {}

        data['bot'] = bot
        data['event'] = _id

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

        logger.info(job_kwargs)

        client = MongoClient(Utility.environment['database']['url'])
        events_db_name = Utility.environment["events"]["queue"]["name"]
        events_db = client.get_database(events_db_name)
        scheduler_collection = Utility.environment["events"]["scheduler"]["collection"]
        job_store_name = events_db.get_collection(scheduler_collection)
        event_server = Utility.environment['events']['server_url']

        job_store_name.insert_one({
            '_id': _id,
            'next_run_time': CallbackScriptUtility.datetime_to_utc_timestamp(next_run_time),
            'job_state': Binary(pickle.dumps(job_kwargs, pickle.HIGHEST_PROTOCOL))
        })

        http_response = ActionUtility.execute_http_request(
            f"{event_server}/api/events/dispatch/{_id}",
            "GET")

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
                    elif isinstance(value, Response):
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

        # Merge dictionary filter
        if data_filters:
            match_filter.update(data_filters)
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
        ])

        return {"data": list(cursor)}

    @staticmethod
    def add_data_analytics(user: str, payload, bot: str = None):
        if not bot:
            raise Exception("Missing bot id")

        if not isinstance(payload, list):
            raise Exception("Payload must be a list of dicts")

        docs = []

        for item in payload:
            docs.append({
                "bot": bot,
                "user": user,
                "collection_name": item.get("collection_name", "").lower().strip(),
                "data": item.get("data"),
                "source": item.get("source", ""),
                "received_at": item.get("received_at") or datetime.utcnow(),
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

        import requests

        llm_server_url = Utility.environment['llm']['url']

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

        response = requests.post(
            f"{llm_server_url}/{bot}/parse/{llm_type}",
            json=payload
        )

        if response.status_code != 200:
            raise Exception(response.text)

        response = response.json()

        if not response.get("success"):
            raise Exception(response)

        result = response.get("data")

        return {
            "full_text": result.get("full_text"),
            "extracted_data": result.get("extracted_data")
        }


    @staticmethod
    def process_instruction(data_list, prompt, operation_type, model_id, llm_type: str = "openrouter",
                            bot: str = None, user: str = None):
        from kairon.shared.admin.data_objects import LLMSecret

        doc = LLMSecret.objects(llm_type="openrouter").first()
        api_key = Utility.decrypt_message(doc.api_key)

        if operation_type == "embedding":

            llm_server_url = Utility.environment['llm']['url']
            payload = {
                "text": data_list,
                "user": user,
                "kwargs": {
                    "model": model_id,
                    "api_key": api_key
                }
            }

            response = requests.request(method="POST",
                                        url=f"{llm_server_url}/{bot}/aembedding/{llm_type}",
                                        json=payload)
            response.raise_for_status()
            response = response.json()
            logger.info(response)

            return {
                "embeddings": response
            }

        else:
            text_input = data_list[0]
            final_prompt = prompt.format(document=text_input)
            payload = {
                "user": user,
                "hyperparameters": {"temperature": 0, "model": model_id},
                "messages": [{"role": "user", "content": final_prompt}]
            }
            llm_server_url = Utility.environment['llm']['url']
            response = requests.request(method="POST",
                                        url=f"{llm_server_url}/{bot}/completion/{llm_type}",
                                        json=payload)

            response.raise_for_status()
            response = response.json()
            extracted_data = response['formatted_response']

            logger.info(response)
            logger.info(extracted_data)

            return extracted_data


    @staticmethod
    def create_vector_collection(collection_name, model_id: str, user: str,
                                 overwrite: bool = False, metadata: list = None, bot: str = None):
        from kairon.shared.cognition.data_objects import CognitionSchema, ColumnMetadata, SchemaMetadata
        from qdrant_client.models import VectorParams, Distance
        from qdrant_client import QdrantClient

        db_url = Utility.environment['vector']['db']

        bot_settings = ActionUtility.get_bot_settings(bot=bot)
        if not bot_settings.get("llm_settings", {}).get("enable_faq", False):
            raise AppException("LLM is disabled, please enable it")

        knowledge_vault_name = collection_name
        collection_name = f"{bot}_{collection_name}_faq_embd"
        schema = {
            "metadata": metadata,
            "collection_name": knowledge_vault_name
        }

        client = QdrantClient(url=db_url)

        collections = client.get_collections().collections
        exists = any(c.name == collection_name for c in collections)
        embeddings = CallbackScriptUtility.process_instruction(["This is a text to get embedding size"],
                                                               "This is test prompt", "embedding", model_id, "openrouter", bot, "admin")
        emb_size = len(embeddings["embeddings"][0])
        embed_config = {
            "size": emb_size,
            "distance": Distance.COSINE
        }
        vector_config = VectorParams(**embed_config)
        if exists and overwrite:
            client.delete_collection(collection_name=collection_name)
            exist = CognitionSchema.objects(bot=bot, collection_name=knowledge_vault_name).first()
            if exist:
                exist.delete()

        if not exists or overwrite:
            client.create_collection(
                collection_name=collection_name,
                vectors_config=vector_config
            )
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
        bot_settings = ActionUtility.get_bot_settings(bot=bot)
        if not bot_settings.get("llm_settings", {}).get("enable_faq", False):
            raise AppException("LLM/FAQ feature is disabled for this bot!")

        payload = {
            "decision_request": body.get("decision_request"),
            "user": body.get("user"),
            "invocation": body.get("invocation") or {}
        }

        rid = get_request_id()
        headers = {REQUEST_ID_HEADER: rid} if rid else None

        timeout = Utility.environment["llm"].get("request_timeout", 30)

        response = requests.post(
            url=(
                f"{Utility.environment['llm']['url']}/"
                f"{urllib.parse.quote(bot)}/"
                f"decision/{llm_type}"
            ),
            json=payload,
            headers=headers,
            timeout=timeout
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
        bot_settings = ActionUtility.get_bot_settings(bot=bot)
        if not bot_settings.get("llm_settings", {}).get("enable_faq", False):
            raise AppException("LLM/FAQ feature is disabled for this bot!")

        rid = get_request_id()
        headers = {REQUEST_ID_HEADER: rid} if rid else None

        timeout = Utility.environment["llm"].get("request_timeout", 30)

        response = requests.post(
            url=(
                f"{Utility.environment['llm']['url']}/"
                f"{urllib.parse.quote(bot)}/"
                f"completion/{llm_type}"
            ),
            json=body,
            headers=headers,
            timeout=timeout
        )
        logger.info("completed")

        response.raise_for_status()

        return response.json()

    @staticmethod
    def get_transcription(llm_type: str, body: dict, bot: str = None):
        bot_settings = ActionUtility.get_bot_settings(bot=bot)
        if not bot_settings.get("llm_settings", {}).get("enable_faq", False):
            raise AppException("LLM/FAQ feature is disabled for this bot!")

        payload = {
            "transcription_request": body.get("transcription_request"),
            "user": body.get("user"),
            "invocation": body.get("invocation") or {}
        }

        rid = get_request_id()
        headers = {REQUEST_ID_HEADER: rid} if rid else None

        timeout = Utility.environment["llm"].get("request_timeout", 30)

        response = requests.post(
            url=(
                f"{Utility.environment['llm']['url']}/"
                f"{urllib.parse.quote(bot)}/"
                f"transcription/{llm_type}"
            ),
            json=payload,
            headers=headers,
            timeout=timeout
        )
        logger.info("completed")

        response.raise_for_status()

        return response.json()

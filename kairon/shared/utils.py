import ast
import asyncio
import hashlib
import html
import io
import mimetypes
import os
import re
import shutil
import string
import tarfile
import tempfile
import uuid
from datetime import datetime, timedelta, date, timezone, time
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from glob import glob, iglob
from html import escape
from io import BytesIO
from pathlib import Path
from secrets import choice
from smtplib import SMTP
from typing import Text, List, Dict, Union, Any, Optional
from urllib.parse import unquote_plus
from urllib.parse import urljoin

import bson
import pandas as pd
import pytz
import requests
import ujson as json
import yaml
from PIL import Image
from botocore.exceptions import ClientError
from bson import InvalidDocument
from dateutil import tz
from fastapi import File, UploadFile, Request
from fastapi.exceptions import RequestValidationError
from jwt import encode, decode, PyJWTError
from loguru import logger
from mongoengine.document import BaseDocument, Document
from mongoengine.errors import ValidationError
from mongoengine.queryset.visitor import QCombination
from networkx import (
    DiGraph,
    Graph,
    is_connected,
    recursive_simple_cycles,
    all_simple_paths,
)
from passlib.context import CryptContext
from password_strength import PasswordPolicy
from password_strength.tests import Special, Uppercase, Numbers, Length
from pymongo.common import _CaseInsensitiveDictionary
from pymongo.errors import InvalidURI
from pymongo.uri_parser import (
    SRV_SCHEME_LEN,
    SCHEME,
    SCHEME_LEN,
    SRV_SCHEME,
    parse_userinfo,
)
from pymongo.uri_parser import _BAD_DB_CHARS, split_options
from requests.adapters import HTTPAdapter, Retry
from smart_config import ConfigLoader
from starlette import status
from starlette.exceptions import HTTPException
from urllib3.util import parse_url
from validators import email as mail_check
from validators.utils import ValidationError as ValidationFailure
from websockets import connect
from pydantic import ValidationError as PValidationError
from .actions.models import ActionParameterType
from .constants import EventClass, UserActivityType
from .constants import (
    MaskingStrategy,
    SYSTEM_TRIGGERED_UTTERANCES,
    ChannelTypes,
    PluginTypes,
)
from .data.constant import (
    TOKEN_TYPE,
    KAIRON_TWO_STAGE_FALLBACK,
    SLOT_TYPE,
    DEFAULT_LLM, RE_ALPHA_NUM
)
from kairon.shared.kairon_yaml_story_writer import kaironYAMLStoryWriter
from .data.dto import KaironStoryStep
from .data.model_data_imporer import KYAMLStoryWriter
from .models import StoryStepType, LlmPromptType, LlmPromptSource
from ..exceptions import AppException
from werkzeug.utils import secure_filename

class Utility:
    """Class contains logic for various utilities"""

    environment = {}
    email_conf = {}
    system_metadata = {}
    llm_metadata = {}
    llm_metadata_file_path = "./metadata/llm_metadata.yml"
    password_policy = PasswordPolicy.from_names(
        length=10,  # min length: 8
        uppercase=1,  # need min. 1 uppercase letters
        numbers=1,  # need min. 1 digits
        special=1,  # need min. 1 special characters
    )
    pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

    @staticmethod
    def valid_password(password: Text):
        """
        validate password against password policy

        :param password: password
        :return: None
        :exception: list of failed policies
        """
        results = Utility.password_policy.test(password)
        if results:
            response = []
            for result in results:
                if isinstance(result, Length):
                    response.append("Password length must be " + str(result.length))
                elif isinstance(result, Special):
                    response.append("Missing " + str(result.count) + " special letter")
                elif isinstance(result, Numbers):
                    response.append("Missing " + str(result.count) + " number")
                elif isinstance(result, Uppercase):
                    response.append(
                        "Missing " + str(result.count) + " uppercase letter"
                    )

            if response:
                raise AppException("\n".join(response))

    @staticmethod
    def get_password_hash(password):
        """
        convert plain password to hashed

        :param password: plain password
        :return: hashed password
        """
        if not Utility.check_empty_string(password):
            return Utility.pwd_context.hash(password)

    @staticmethod
    def check_empty_string(value: str):
        """
        checks for empty string

        :param value: string value
        :return: boolean
        """
        if not value:
            return True
        if not value.strip():
            return True
        else:
            return False

    @staticmethod
    def check_character_limit(value: str):
        """
        checks for character limit

        :param value: string value
        :return: boolean
        """
        return len(value) <= 60

    @staticmethod
    def retrieve_search_payload_and_embedding_payload(data: Any, metadata: Dict):
        from .cognition.processor import CognitionDataProcessor

        search_payload = {}
        create_embedding_data = {}
        for metadata_dict in metadata["metadata"]:
            column_name = metadata_dict["column_name"]
            if column_name in data.keys():
                converted_value = CognitionDataProcessor.validate_column_values(
                    data, metadata_dict
                )
                if converted_value and metadata_dict["enable_search"]:
                    search_payload[column_name] = converted_value
                if converted_value and metadata_dict["create_embeddings"]:
                    create_embedding_data[column_name] = converted_value
        create_embedding_data = json.dumps(create_embedding_data)
        return search_payload, create_embedding_data

    @staticmethod
    def validate_slot_initial_value_and_values(slot_value: Dict):
        initial_value = slot_value.get("initial_value")
        slot_type = slot_value.get("type")
        if isinstance(initial_value, str) and Utility.check_empty_string(initial_value):
            raise AppException("initial value must not be an empty string")

        if initial_value:
            if slot_type == SLOT_TYPE.TEXT.value and not isinstance(initial_value, str):
                raise AppException("initial value for type Text must be a string")
            elif slot_type == SLOT_TYPE.BOOLEAN.value and not isinstance(
                initial_value, bool
            ):
                raise AppException(
                    "initial value for type Boolean must be a true or false"
                )
            elif slot_type == SLOT_TYPE.LIST.value and not isinstance(
                initial_value, list
            ):
                raise AppException(
                    "initial value for type List must be a list of elements"
                )
            elif slot_type == SLOT_TYPE.FLOAT.value:
                if not isinstance(initial_value, int) and not isinstance(
                    initial_value, float
                ):
                    raise AppException(
                        "initial value for type Float must be a numeric value"
                    )

        if slot_type == SLOT_TYPE.FLOAT.value:
            min_value = slot_value.get("min_value")
            max_value = slot_value.get("max_value")
            if (
                min_value
                and not isinstance(min_value, int)
                and not isinstance(min_value, float)
            ):
                raise AppException("min_value must be a numeric value")
            if (
                max_value
                and not isinstance(max_value, int)
                and not isinstance(max_value, float)
            ):
                raise AppException("max_value must be a numeric value")
            if min_value and max_value and min_value > max_value:
                raise AppException("min_value must be less than max_value")
        elif slot_type == SLOT_TYPE.CATEGORICAL.value:
            values = slot_value.get("values")
            if values and len(values) == values.count(None):
                raise AppException("only None is not valid values for Categorical type")

    @staticmethod
    def validate_document_list(documents: List[BaseDocument]):
        """
        validates list of documents

        :param documents: list of documents
        :return: None
        """
        if documents:
            for document in documents:
                document.validate()

    @staticmethod
    def load_yaml(file: Text):
        """
        loads yaml file

        :param file: yaml file path
        :return: dict
        """
        with open(file) as fp:
            return yaml.safe_load(fp)

    @staticmethod
    def load_environment(env="system_file"):
        """
        Loads the environment variables and their values from the
        system.yaml file for defining the working environment of the app

        :return: None
        """
        Utility.environment = ConfigLoader(os.getenv(env, "./system.yaml")).get_config()
        Utility.load_system_metadata()

    @staticmethod
    def load_system_metadata():
        """
        Loads the metadata for various actions including integrations
        and role based access control.

        :return: None
        """
        parent_dir = "./metadata/**.yml"
        for file in glob(parent_dir):
            if file != Utility.llm_metadata_file_path:
                Utility.system_metadata.update(
                    Utility.load_yaml(file)
                )

    @staticmethod
    def retrieve_field_values(document: Document, field: str, *args, **kwargs):
        """
        Retrieve particular fields in document if exists, else returns None.
        This should only be used when the field is a required field in the document.

        :param document: document type
        :param field: field to retrieve from documents
        :param kwargs: filter parameters
        :return: list of values for a particular field if document exists else None
        """
        documents = document.objects(args, **kwargs)
        values = None
        if documents.__len__():
            values = [getattr(doc, field) for doc in documents]
        return values

    @staticmethod
    def check_base_fields(document: Document, **kwargs):
        base_fields = ["bot", "account"]
        for base_field in base_fields:
            if base_field in document._db_field_map.keys():
                field = getattr(document, base_field)
                if field.required and base_field not in kwargs:
                    raise AppException(
                        f"Field {base_field} is required to check if document exist"
                    )

    @staticmethod
    def is_exist(
        document: Document,
        exp_message: Text = None,
        raise_error=True,
        check_base_fields=True,
        *args,
        **kwargs,
    ):
        """
        check if document exist

        :param document: document type
        :param exp_message: exception message
        :param raise_error: boolean to raise exception
        :param check_base_fields: boolean to check base fields
        :param kwargs: filter parameters
        :return: boolean
        """
        if check_base_fields:
            Utility.check_base_fields(document, **kwargs)
        doc = document.objects(args, **kwargs)
        if doc.__len__():
            if raise_error:
                if Utility.check_empty_string(exp_message):
                    raise AppException("Exception message cannot be empty")
                raise AppException(exp_message)
            else:
                return True
        else:
            if not raise_error:
                return False

    @staticmethod
    def is_exist_query(
        document: Document,
        query: QCombination,
        exp_message: Text = None,
        raise_error=True,
    ):
        """
        check if document exist

        :param document: document type
        :param exp_message: exception message
        :param raise_error: boolean to raise exception
        :param kwargs: filter parameters
        :return: boolean
        """
        doc = document.objects(query)
        if doc.__len__():
            if raise_error:
                if Utility.check_empty_string(exp_message):
                    raise AppException("Exception message cannot be empty")
                raise AppException(exp_message)
            else:
                return True
        else:
            if not raise_error:
                return False

    @staticmethod
    def get_latest_file(folder, extension_pattern="*"):
        """
        Fetches latest file.
        If extension is provided, latest file with that extension is retrieved.
        By default, latest file in the folder is retrieved and can be of any type.
        Example extension patterns: "*.tar.gz", "*.zip", etc.

        :param folder: folder path
        :param extension_pattern: file extension as a regular expression
        :return: latest file
        """
        logger.info(f"Model path: {folder}")
        if not os.path.exists(folder):
            raise AppException("Folder does not exists!")
        return max(iglob(os.path.join(folder, extension_pattern)), key=os.path.getctime)

    @staticmethod
    def deploy_model(endpoint: Dict, bot: Text):
        """
        deploys the model to the specified endpoint

        :param endpoint: endpoint configuration
        :param bot: bot id
        :return: endpoint deployed response
        """
        from rasa.shared.constants import DEFAULT_MODELS_PATH

        if not endpoint or not endpoint.get("bot_endpoint"):
            raise AppException("Please configure the bot endpoint for deployment!")
        headers = {"Content-type": "application/json", "Accept": "text/plain"}
        url = endpoint["bot_endpoint"].get("url")
        if endpoint["bot_endpoint"].get("token_type") and endpoint["bot_endpoint"].get(
            "token"
        ):
            headers["Authorization"] = (
                endpoint["bot_endpoint"].get("token_type")
                + " "
                + endpoint["bot_endpoint"].get("token")
            )
        try:
            model_file = Utility.get_latest_file(os.path.join(DEFAULT_MODELS_PATH, bot))
            response = requests.put(
                url + "/model",
                json={"model_file": model_file},
                headers=headers,
            )

            if response.status_code == 204:
                result = "Model was successfully replaced."
            else:
                json_response = response.json()
                if isinstance(json_response, str):
                    result = escape(json_response)
                elif isinstance(json_response, dict):
                    if "message" in json_response:
                        result = escape(json_response["message"])
                    elif "reason" in json_response:
                        result = escape(json_response["reason"])
                    else:
                        result = None
                else:
                    result = None
        except requests.exceptions.ConnectionError:
            raise AppException("Host is not reachable")
        except Exception as e:
            raise AppException(e)
        return result, model_file

    @staticmethod
    def generate_password(size=8, chars=string.ascii_letters + string.digits):
        """
        generates password

        :param size: size of password
        :param chars: password combination
        :return: generated password
        """
        return "".join(choice(chars) for _ in range(size))

    @staticmethod
    def make_dirs(path: Text, raise_exception_if_exists=False):
        if os.path.exists(path):
            if raise_exception_if_exists:
                raise AppException("Directory exists!")
        else:
            os.makedirs(path)

    @staticmethod
    def write_to_file(file: Text, data: bytes):
        """
        open file in binary mode

        :param file: file path
        :param data: data to write
        :return: None
        """
        with open(file, "wb") as w:
            w.write(data)
            w.flush()

    @staticmethod
    def delete_directory(path: Text, ignore_errors: bool = False):
        """
        deletes directory with all files

        :param path: directory path
        :param ignore_errors: ignore errors
        :return: None
        """
        logger.info(f"deleting data from path: {path}")
        shutil.rmtree(path, ignore_errors)


    @staticmethod
    def remove_file_path(path: Text, default_path: Text = None):
        path_obj = Path(path)

        if default_path:
            default_obj = Path(default_path)

            if default_obj.exists():
                if default_obj.resolve().is_relative_to(path_obj.resolve()):
                    default_obj.unlink()
                else:
                    raise ValueError(
                        f"Default path '{default_path}' is not inside '{path}'."
                    )
        else:
            if path_obj.exists():
                path_obj.unlink()


    @staticmethod
    def copy_model_file_to_directory(input_file_path: Text, output_path: Text):
        if not os.path.exists(output_path):
            os.makedirs(output_path)
        model_file = os.path.basename(input_file_path)
        shutil.copy(input_file_path, output_path)
        return model_file

    @staticmethod
    def load_file_in_memory(file: Text):
        """
        load file in memory

        :param file: file path
        :return: bytes
        """
        data = BytesIO()
        with open(file, "rb") as fo:
            data.write(fo.read())
        data.seek(0)
        os.remove(file)
        return data

    @staticmethod
    def delete_document(documents: List[Document], bot: Text, user: Text, **kwargs):
        """
        perform soft delete on list of mongo collections

        :param documents: list of mongo collections
        :param bot: bot id
        :param user: user id
        :return: NONE
        """
        from kairon.shared.data.signals import push_bulk_update_notification

        for document in documents:
            kwargs["bot"] = bot
            update = {"set__user": user, "set__timestamp": datetime.utcnow()}
            if "status" in document._db_field_map:
                kwargs["status"] = True
                update["set__status"] = False
            fetched_documents = document.objects(**kwargs)
            if fetched_documents.count() > 0:
                list(fetched_documents)
                fetched_documents.update(**update)
                kwargs["event_type"] = "delete"
                push_bulk_update_notification(document, fetched_documents, **kwargs)

    @staticmethod
    def hard_delete_document(documents: List[Document], bot: Text, **kwargs):
        """
        perform hard delete on list of mongo collections

        :param documents: list of mongo collections
        :param bot: bot id
        :param user: user id
        :return: NONE
        """
        for document in documents:
            kwargs["bot"] = bot
            user = kwargs.pop("user", "System")
            fetched_documents = document.objects(**kwargs)
            for doc in fetched_documents:
                doc["user"] = user
                doc.delete()

    @staticmethod
    def extract_db_config(uri: str):
        """
        extract username, password and host with port from mongo uri

        :param uri: mongo uri
        :return: username, password, scheme, hosts
        """
        user = None
        passwd = None
        dbase = None
        collection = None
        options = _CaseInsensitiveDictionary()
        is_mock = False
        if uri.startswith("mongomock://"):
            uri = uri.replace("mongomock://", "mongodb://", 1)
            is_mock = True

        if uri.startswith(SCHEME):
            scheme_free = uri[SCHEME_LEN:]
            scheme = uri[:SCHEME_LEN]
        elif uri.startswith(SRV_SCHEME):
            scheme_free = uri[SRV_SCHEME_LEN:]
            scheme = uri[:SRV_SCHEME_LEN]
        else:
            raise InvalidURI(
                "Invalid URI scheme: URI must "
                "begin with '%s' or '%s'" % (SCHEME, SRV_SCHEME)
            )

        if not scheme_free:
            raise InvalidURI("Must provide at least one hostname or IP.")

        host_part, _, _ = scheme_free.partition("/")
        host_part, _, path_part = scheme_free.partition("/")
        if not host_part:
            host_part = path_part
            path_part = ""

        if not path_part and "?" in host_part:
            raise InvalidURI(
                "A '/' is required between " "the host list and any options."
            )

        if path_part:
            dbase, _, opts = path_part.partition("?")
            if dbase:
                dbase = unquote_plus(dbase)
                if "." in dbase:
                    dbase, collection = dbase.split(".", 1)
                if _BAD_DB_CHARS.search(dbase):
                    raise InvalidURI('Bad database name "%s"' % dbase)
            else:
                dbase = None

            if opts:
                options.update(split_options(opts, True, False, True))

        if "@" in host_part:
            userinfo, _, hosts = host_part.rpartition("@")
            user, passwd = parse_userinfo(userinfo)
            hosts = scheme + hosts
        else:
            hosts = scheme + host_part

        settings = {
            "username": user,
            "password": passwd,
            "host": hosts,
            "db": dbase,
            "options": options,
            "collection": collection,
        }

        if is_mock:
            settings["is_mock"] = is_mock
        return settings

    @staticmethod
    def get_local_mongo_store(bot: Text, domain):
        """
        create local mongo tracker

        :param bot: bot id
        :param domain: domain data
        :return: mongo tracker
        """
        from kairon.shared.trackers import KMongoTrackerStore

        config = Utility.get_local_db()
        logger.debug(
            f"Loading tracker host:{config.get('host')}, db:{config.get('db')}, collection:{bot}"
        )
        return KMongoTrackerStore(
            domain=domain,
            host=config["host"],
            db=config["db"],
            collection=bot,
            username=config.get("username"),
            password=config.get("password"),
            auth_source=config["options"].get("authSource")
            if config["options"].get("authSource")
            else "admin",
        )

    @staticmethod
    def special_match(strg, search=re.compile(r"[^a-zA-Z0-9_]").search):
        """
        check if string contains special character other than allowed ones

        :param strg: text value
        :param search: search pattern
        :return: boolen
        """
        return bool(search(strg))

    @staticmethod
    def list_directories(path: Text):
        """
        list all the directories in given path

        :param path: directory path
        :return: list of directories
        """
        return list(os.listdir(path))

    @staticmethod
    def list_files(path: Text, extensions=None):
        """
        list all the files in directory

        :param path: directory path
        :param extensions: extension to search
        :return: file list
        """
        if extensions is None:
            extensions = ["yml", "yaml"]
        files = [glob(os.path.join(path, "*." + extension)) for extension in extensions]
        return sum(files, [])

    @staticmethod
    def load_email_configuration():
        """
        Loads the variables from the
        email.yaml file
        """

        Utility.email_conf = ConfigLoader(
            os.getenv("EMAIL_CONF", "./email.yaml")
        ).get_config()

    @staticmethod
    def convert_date_to_string(date_obj: date = datetime.utcnow().date()):
        return date_obj.strftime("%Y-%m-%d")

    @staticmethod
    def get_timestamp_from_date(date_obj: date = datetime.utcnow().date()):
        date_time = datetime.now().replace(date_obj.year, date_obj.month, date_obj.day)
        return date_time.timestamp()

    @staticmethod
    def get_end_of_till_date(till_date: float):
        dt = datetime.fromtimestamp(till_date, tz=timezone.utc)
        end_of_day = datetime.combine(dt.date(), time(18, 29, 59, tzinfo=dt.tzinfo))
        return end_of_day.timestamp()

    @staticmethod
    def get_back_date_1month(request: Request):
        key = "from_date"
        if not request.query_params.get(key):
            return date.today() - timedelta(30)
        else:
            return date.fromisoformat(request.query_params.get(key))

    @staticmethod
    def get_back_date_6month(request: Request) -> date:
        key = "from_date"
        if not request.query_params.get(key):
            return date.today() - timedelta(180)
        else:
            return date.fromisoformat(request.query_params.get(key))

    @staticmethod
    def get_to_date(request: Request):
        date_str = request.query_params.get("till_date") or request.query_params.get("to_date")
        if not date_str:
            return date.today()
        else:
            return date.fromisoformat(date_str)

    @staticmethod
    def validate_from_date_and_to_date(from_date: date, to_date: date):
        six_months_back_date = (datetime.utcnow() - timedelta(6 * 30)).date()
        today_date = datetime.utcnow().date()
        if six_months_back_date > from_date or from_date > today_date:
            logger.info(f"from_date: {from_date}, to_date: {to_date}, six_month_back_date: {six_months_back_date}, today_date: {today_date}")
            raise AppException("from_date should be within six months and today date")
        elif six_months_back_date > to_date or to_date > today_date:
            logger.info(
                f"from_date: {from_date}, to_date: {to_date}, six_month_back_date: {six_months_back_date}, today_date: {today_date}")
            raise AppException("to_date should be within six months and today date")
        elif from_date >= to_date:
            raise AppException("from_date must be less than to_date")

    @staticmethod
    def get_local_db(url=None, db_name=None):
        if not url:
            url = Utility.environment["database"]["url"]
        config = Utility.extract_db_config(url)
        if not db_name:
            db_name = Utility.environment["database"]["test_db"]
        config["db"] = db_name
        return config

    @staticmethod
    def http_request(
        method: str,
        url: str,
        token: str = None,
        user: str = None,
        json_dict: Dict = None,
    ):
        logger.info("agent event started " + url)
        headers = {"content-type": "application/json"}
        if user:
            headers["X-USER"] = user
        if token:
            headers["Authorization"] = "Bearer " + token
        if method.lower() == "get":
            response = requests.request(
                method, url, headers=headers, params=json_dict, timeout=5
            )
        else:
            response = requests.request(
                method, url, headers=headers, json=json_dict, timeout=5
            )
        logger.info("agent event completed" + response.content.decode("utf8"))
        return response.content.decode("utf8")

    @staticmethod
    async def websocket_request(uri: Text, msg: Text):
        logger.info(f"initiating websocket connection: {uri}")
        async with connect(uri) as web_socket:
            await web_socket.send(msg)
            await web_socket.close()
        logger.info("websocket request completed")

    @staticmethod
    async def upload_document(doc):
        if not (
            doc.filename.lower().endswith(".pdf")
            or doc.filename.lower().endswith(".docx")
        ):
            raise AppException("Invalid File Format")
        folder_path = "data_generator"
        if not os.path.exists(folder_path):
            os.makedirs(folder_path)
        destination = os.path.join(folder_path, doc.filename)
        with Path(destination).open("wb") as buffer:
            shutil.copyfileobj(doc.file, buffer)
        return destination

    @staticmethod
    def move_old_models(path, model):
        if os.path.isdir(path):
            new_path = os.path.join(path, "old_model")
            if not os.path.exists(new_path):
                os.mkdir(new_path)
            for cleanUp in glob(os.path.join(path, "*.tar.gz")):
                if model != cleanUp:
                    shutil.move(cleanUp, new_path)

    @staticmethod
    def copy_file_to_dir(input_path: Text, output_path: Text):
        if not os.path.exists(output_path):
            os.makedirs(output_path)
        file_name = os.path.basename(input_path)
        output_file_path = os.path.join(output_path, file_name)
        shutil.copy(input_path, output_file_path)

    @staticmethod
    def copy_pretrained_model(bot: Text, template_name: Text):
        output_path = f"models/{bot}"
        tempdir = tempfile.mkdtemp()
        try:
            template_name = secure_filename(template_name)
            model_path = f"template/use-cases/{template_name}/models"
            if os.path.exists(model_path):
                model_file = Utility.get_latest_file(
                    model_path
                )
                modified_model = Utility.__modify_bot_in_domain(bot, model_file, tempdir)
                Utility.copy_file_to_dir(modified_model, output_path)
        finally:
            Utility.delete_directory(tempdir)

    @staticmethod
    def __modify_bot_in_domain(bot: Text, model_file: Text, tempdir: Text):
        updated_model = (
            f"{tempdir}/{datetime.utcnow().strftime('%Y%m%d-%H%M%S')}.tar.gz"
        )
        with tarfile.open(model_file, "r:gz") as model:
            model.extractall(tempdir)

            metadata = json.load(open(f"{tempdir}/metadata.json"))
            metadata["domain"]["slots"]["bot"]["initial_value"] = bot
            json.dump(metadata, open(f"{tempdir}/metadata.json", "w"))

            domain = Utility.read_yaml(
                f"{tempdir}/components/domain_provider/domain.yml"
            )
            domain["slots"]["bot"]["initial_value"] = bot
            yaml.safe_dump(
                domain, open(f"{tempdir}/components/domain_provider/domain.yml", "w")
            )
            Utility.build_tar(tempdir, updated_model)
            return updated_model

    @staticmethod
    def build_tar(source_dir: Text, output_filename: Text):
        with tarfile.open(output_filename, "w:gz") as tar:
            tar.add(source_dir, arcname="")

    @staticmethod
    def read_yaml(path: Text, raise_exception: bool = False):
        content = None
        if os.path.exists(path):
            content = yaml.load(open(path), Loader=yaml.SafeLoader)
        else:
            if raise_exception:
                raise AppException("Path does not exists!")
        return content

    @staticmethod
    def replace_file_name(msg: str, root_dir: str):
        regex = "(('*\"*{0}).*(/{1}'*\"*))"
        root_dir = root_dir.replace("\\", "/")
        files = [
            "nlu.yml",
            "domain.yml",
            "config.yml",
            "stories.yml",
            "nlu.yaml",
            "domain.yaml",
            "config.yaml",
            "stories.yaml",
            "nlu.yml",
            "stories.yml",
        ]
        for file in files:
            file_regex = regex.format(root_dir, file)
            msg = re.sub(file_regex, file, msg)
        return msg

    @staticmethod
    def build_lambda_payload(env_var: dict):
        """Creates request body for lambda."""
        event_request = [
            {"name": key.upper(), "value": value} for key, value in env_var.items()
        ]
        return event_request

    @staticmethod
    def add_or_update_epoch(configs: dict, epochs_to_set: dict):
        if epochs_to_set.get("nlu_epochs"):
            component = next(
                (
                    comp
                    for comp in configs["pipeline"]
                    if comp["name"] == "DIETClassifier"
                ),
                {},
            )
            if not component:
                component["name"] = "DIETClassifier"
                configs["pipeline"].append(component)
            component["epochs"] = epochs_to_set.get("nlu_epochs")

        if epochs_to_set.get("response_epochs"):
            component = next(
                (
                    comp
                    for comp in configs["pipeline"]
                    if comp["name"] == "ResponseSelector"
                ),
                {},
            )
            if not component:
                component["name"] = "ResponseSelector"
                configs["pipeline"].append(component)
            component["epochs"] = epochs_to_set.get("response_epochs")

        if epochs_to_set.get("ted_epochs"):
            component = next(
                (comp for comp in configs["policies"] if comp["name"] == "TEDPolicy"),
                {},
            )
            if not component:
                component["name"] = "TEDPolicy"
                configs["policies"].append(component)
            component["epochs"] = epochs_to_set.get("ted_epochs")

    @staticmethod
    def generate_token(email: str, minutes_to_expire=1440):
        """
        Used to encode the mail id into a token.

        :param email: mail id of the recipient
        :param minutes_to_expire: time in minutes until the token expires
        :return: the token with encoded mail id
        """
        encoded_jwt = Utility.generate_token_payload(
            {"mail_id": email}, minutes_to_expire
        )
        return encoded_jwt

    @staticmethod
    def generate_token_payload(payload: dict, minutes_to_expire=1440):
        """
        Used to encode the payload of type dict into a token.

        :param payload: dict data
        :param minutes_to_expire: time in minutes until the token expires
        :return: the token
        """

        expire = datetime.utcnow() + timedelta(minutes=minutes_to_expire)
        payload.update({"exp": expire})
        encoded_jwt = encode(
            payload,
            Utility.environment["security"]["secret_key"],
            algorithm=Utility.environment["security"]["algorithm"],
        )
        return encoded_jwt

    @staticmethod
    def verify_token(token: str):
        """
        Used to check if token is valid

        :param token: the token from the confirmation link
        :return: decoded_jwt
        """
        try:
            decoded_jwt = Utility.decode_limited_access_token(token)
            return decoded_jwt

        except Exception as e:
            raise AppException("Invalid token")

    @staticmethod
    def decode_limited_access_token(token: Text):
        try:
            decoded_jwt = decode(
                token,
                Utility.environment["security"]["secret_key"],
                algorithms=[Utility.environment["security"]["algorithm"]],
            )
            if decoded_jwt.get("version") == "2.0":
                claims_str = Utility.decrypt_message(decoded_jwt["sub"])
                decoded_jwt = json.loads(claims_str)
            return decoded_jwt
        except PyJWTError:
            raise PyJWTError("Invalid token")

    @staticmethod
    def validate_bot_specific_token(bot: Text, token: Text):
        from kairon.shared.account.processor import AccountProcessor

        claims = Utility.decode_limited_access_token(token)
        bot_config = AccountProcessor.get_bot(bot)
        multilingual_bots = list(AccountProcessor.get_multilingual_bots(bot))
        multilingual_bots = set(map(lambda bot_info: bot_info["id"], multilingual_bots))

        if bot_config["account"] != claims["account"] or bot not in multilingual_bots:
            raise AppException("Invalid token")
        return claims

    @staticmethod
    def load_json_file(path: Text, raise_exc: bool = True):
        if not os.path.exists(path) and raise_exc:
            raise AppException("file not found")
        config = json.load(open(path))
        return config

    @staticmethod
    def download_csv(
        data, message="No data available!", filename="conversation_history.csv"
    ):
        if not data:
            raise AppException(message)
        else:
            df = pd.json_normalize(data)
            for col in df.columns:
                if col.endswith(".$date"):
                    col_name = col.replace(".$date", "")
                    df[col_name] = pd.to_datetime(df[col], unit="ms")
                    df = df.drop(col, axis=1)
            temp_path = tempfile.mkdtemp()
            file_path = os.path.join(temp_path, filename)
            df.to_csv(file_path, index=False)
            return file_path, temp_path

    @staticmethod
    def mongoengine_connection(url=None):
        if not url:
            url = Utility.environment["database"]["url"]
        config = Utility.extract_db_config(url)
        options = config.pop("options")
        config.pop("collection")
        if "replicaset" in options:
            config["replicaSet"] = options["replicaset"]
        if "authsource" in options:
            config["authentication_source"] = options["authsource"]
        if "authmechanism" in options:
            config["authentication_mechanism"] = options["authmechanism"]
        if Utility.environment["env"] == "test":
            from mongomock import MongoClient

            config["db"] = "mongoenginetest"
            config["mongo_client_class"] = MongoClient
        return config

    @staticmethod
    def get_action_url(endpoint):
        from rasa.utils.endpoints import EndpointConfig

        if endpoint and endpoint.get("action_endpoint"):
            return EndpointConfig(url=endpoint["action_endpoint"]["url"])
        elif Utility.environment["action"].get("url"):
            return EndpointConfig(url=Utility.environment["action"].get("url"))
        else:
            return None

    @staticmethod
    def get_lock_store(bot: Text):
        from rasa.utils.endpoints import EndpointConfig
        from rasa.core.lock_store import LockStore

        if not Utility.check_empty_string(Utility.environment["lock_store"].get("url")):
            lock_store_config = Utility.environment["lock_store"].copy()
            lock_store_config["key_prefix"] = bot
            for param in ["url", "port", "password", "db"]:
                if not lock_store_config.get(param):
                    lock_store_config.pop(param)

            config = EndpointConfig(**lock_store_config)
            return LockStore.create(config)

        return None

    @staticmethod
    def is_data_import_allowed(summary: dict, bot: Text, user: Text):
        from ..shared.data.processor import MongoProcessor

        bot_settings = MongoProcessor.get_bot_settings(bot, user)
        if bot_settings.force_import:
            return True
        if bot_settings.ignore_utterances:
            is_data_valid = all(
                [not summary[key] for key in summary.keys() if "utterances" != key]
            )
        else:
            is_data_valid = all([not summary[key] for key in summary.keys()])
        return is_data_valid

    @staticmethod
    def write_training_data(
            nlu,
            domain,
            config: dict,
            stories,
            rules=None,
            actions: dict = None,
            chat_client_config: dict = None,
            multiflow_stories: dict = None,
            bot_content: list = None,
            other_collections: dict = None,
    ):
        """
        convert mongo data  to individual files

        :param nlu: nlu data
        :param domain: domain data
        :param stories: stories data
        :param config: config data
        :param chat_client_config: chat_client_config data
        :param rules: rules data
        :param actions: action configuration data
        :param multiflow_stories: multiflow_stories configurations
        :param bot_content: bot content
        :param other_collections: other collections used by the bot
        :return: files path
        """
        from rasa.shared.core.training_data.story_writer.yaml_story_writer import (
            YAMLStoryWriter,
        )
        from rasa.shared.constants import (
            DEFAULT_CONFIG_PATH,
            DEFAULT_DATA_PATH,
            DEFAULT_DOMAIN_PATH,
        )
        from rasa.shared.importers.rasa import Domain

        temp_path = tempfile.mkdtemp()
        data_path = os.path.join(temp_path, DEFAULT_DATA_PATH)
        os.makedirs(data_path)
        nlu_path = os.path.join(data_path, "nlu.yml")
        domain_path = os.path.join(temp_path, DEFAULT_DOMAIN_PATH)
        stories_path = os.path.join(data_path, "stories.yml")
        config_path = os.path.join(temp_path, DEFAULT_CONFIG_PATH)
        rules_path = os.path.join(data_path, "rules.yml")
        actions_path = os.path.join(temp_path, "actions.yml")
        chat_client_config_path = os.path.join(temp_path, "chat_client_config.yml")
        multiflow_stories_config_path = os.path.join(temp_path, "multiflow_stories.yml")
        bot_content_path = os.path.join(temp_path, "bot_content.yml")
        other_collections_path = os.path.join(temp_path, "other_collections.yml")
        nlu_as_str = nlu.nlu_as_yaml().encode()
        config_as_str = yaml.dump(config).encode()

        if isinstance(domain, Domain):
            domain_as_str = domain.as_yaml().encode()
            Utility.write_to_file(domain_path, domain_as_str)
        elif isinstance(domain, Dict):
            yaml.safe_dump(domain, open(domain_path, "w"))
        Utility.write_to_file(nlu_path, nlu_as_str)
        Utility.write_to_file(config_path, config_as_str)
        story_writer = kaironYAMLStoryWriter()
        story_writer.dump(stories_path, stories.story_steps)
        if rules:
            KYAMLStoryWriter().dump(rules_path, rules.story_steps)
        if actions:
            actions_as_str = yaml.dump(actions).encode()
            Utility.write_to_file(actions_path, actions_as_str)
        if chat_client_config:
            chat_client_config_as_str = yaml.dump(chat_client_config).encode()
            Utility.write_to_file(chat_client_config_path, chat_client_config_as_str)
        if multiflow_stories:
            multiflow_stories_as_str = yaml.dump(multiflow_stories).encode()
            Utility.write_to_file(
                multiflow_stories_config_path, multiflow_stories_as_str
            )
        bot_content_as_str = yaml.dump(bot_content).encode()
        Utility.write_to_file(
            bot_content_path, bot_content_as_str
        )
        if other_collections:
            other_collections_as_str = yaml.dump(other_collections).encode()
            Utility.write_to_file(
                other_collections_path, other_collections_as_str
            )
        return temp_path

    @staticmethod
    def create_zip_file(
            nlu,
            domain,
            stories,
            config: Dict,
            bot: Text,
            rules=None,
            actions: Dict = None,
            multiflow_stories: Dict = None,
            chat_client_config: Dict = None,
            bot_content: List = None,
            other_collections: Dict = None,
    ):
        """
        adds training files to zip

        :param nlu: nlu data
        :param domain: domain data
        :param stories: stories data
        :param config: config data
        :param chat_client_config: chat_client_config data
        :param bot: bot id
        :param rules: rules data
        :param actions: action configurations
        :param multiflow_stories: multiflow_stories configurations
        :param bot_content: bot_content
        :param other_collections: other collections used by the bot
        :return: None
        """
        directory = Utility.write_training_data(
            nlu,
            domain,
            config,
            stories,
            rules,
            actions,
            chat_client_config,
            multiflow_stories,
            bot_content,
            other_collections
        )
        zip_path = os.path.join(tempfile.gettempdir(), bot)
        zip_file = shutil.make_archive(zip_path, format="zip", root_dir=directory)
        shutil.rmtree(directory)
        return zip_file

    @staticmethod
    def verify_password(plain_password, hashed_password):
        """
        verify password on constant time

        :param plain_password: user password
        :param hashed_password: saved password
        :return: boolean
        """
        return Utility.pwd_context.verify(plain_password, hashed_password)

    @staticmethod
    async def chat(data: Text, bot: Text, user: Text, email: Text):
        if Utility.check_empty_string(data):
            raise AppException("data cannot be empty")
        if Utility.environment.get("model") and Utility.environment["model"][
            "agent"
        ].get("url"):
            from kairon.shared.auth import Authentication

            agent_url = Utility.environment["model"]["agent"].get("url")
            token, _ = Authentication.generate_integration_token(
                bot, email, expiry=5, token_type=TOKEN_TYPE.CHANNEL.value
            )
            response = Utility.http_request(
                "post",
                urljoin(agent_url, f"/api/bot/{bot}/chat"),
                token,
                user,
                json_dict={"data": data},
            )
            return json.loads(response)
        else:
            raise AppException("Agent config not found!")

    @staticmethod
    def reload_model(bot: Text, email: Text):
        from kairon.shared.account.activity_log import UserActivityLogger

        exc = None
        status = "Initiated"
        try:
            if Utility.environment.get("model") and Utility.environment["model"][
                "agent"
            ].get("url"):
                from kairon.shared.auth import Authentication

                agent_url = Utility.environment["model"]["agent"].get("url")
                token, _ = Authentication.generate_integration_token(
                    bot, email, expiry=5, token_type=TOKEN_TYPE.CHANNEL.value
                )
                response = Utility.http_request(
                    "get", urljoin(agent_url, f"/api/bot/{bot}/reload"), token, email
                )
                return json.loads(response)
            else:
                raise AppException("Agent config not found!")
        except Exception as e:
            logger.exception(e)
            exc = str(e)
            status = "Failed"
            raise AppException(e)
        finally:
            UserActivityLogger.add_log(
                a_type=UserActivityType.model_reload.value,
                email=email,
                bot=bot,
                data={"username": email, "exception": exc, "status": status},
            )

    @staticmethod
    def validate_edit_template_request(data: Dict):
        non_editable_keys = ["name", "category", "language"]
        if any(key in data for key in non_editable_keys):
            raise AppException(
                'Only "components" and "allow_category_change" fields can be edited!'
            )

    @staticmethod
    def trigger_history_server_request(
        bot: Text,
        endpoint: Text,
        request_body: dict = None,
        request_method: str = "GET",
        return_json: bool = True,
    ):
        from kairon.shared.data.processor import MongoProcessor

        headers = {}
        mongo_processor = MongoProcessor()
        history_server = mongo_processor.get_history_server_endpoint(bot)
        if not Utility.check_empty_string(history_server.get("token")):
            headers = {"Authorization": f'Bearer {history_server["token"]}'}
        if not request_body:
            request_body = {}
        url = urljoin(history_server["url"], endpoint)
        try:
            logger.info(f"url : {url} {request_body}")
            response = requests.request(
                request_method, url, headers=headers, json=request_body
            )
            logger.info(f"url : {response.url} {response.request.body}")
            if return_json:
                return response.json()
            else:
                return response
        except requests.exceptions.ConnectionError as e:
            logger.error(str(e))
            raise AppException(f"Unable to connect to history server: {str(e)}")

    @staticmethod
    def encrypt_message(msg: Text):
        from cryptography.fernet import Fernet

        key = Utility.environment["security"]["fernet_key"]
        fernet = Fernet(key.encode("utf-8"))
        encoded_msg = msg.encode("utf-8")
        encrypted_msg = fernet.encrypt(encoded_msg)
        return encrypted_msg.decode("utf-8")

    @staticmethod
    def decrypt_message(msg: Text):
        from cryptography.fernet import Fernet

        key = Utility.environment["security"]["fernet_key"]
        fernet = Fernet(key.encode("utf-8"))
        encoded_msg = msg.encode("utf-8")
        decrypted_msg = fernet.decrypt(encoded_msg)
        return decrypted_msg.decode("utf-8")

    @staticmethod
    def process_sender_id(msg: Text):
        """
        Decrypts msg if it is a valid encrypted token, otherwise returns it unchanged.
        """
        from cryptography.fernet import InvalidToken

        if not msg or not isinstance(msg, str):
            return msg
        try:
            return Utility.decrypt_message(msg)
        except InvalidToken:
            return msg

    @staticmethod
    def get_latest_model(bot: Text):
        """
        fetches the latest model from the path

        :param bot: bot id
        :return: latest model path
        """
        from rasa.shared.constants import DEFAULT_MODELS_PATH

        model_file = os.path.join(DEFAULT_MODELS_PATH, bot)
        return Utility.get_latest_file(model_file, "*.tar.gz")

    @staticmethod
    def delete_models(bot: Text):
        """
        fetches the latest model from the path

        :param bot: bot id
        :return: latest model path
        """
        from rasa.shared.constants import DEFAULT_MODELS_PATH

        retain_cnt = Utility.environment["model"]["retention"]
        model_file = os.path.join(DEFAULT_MODELS_PATH, bot, "old_model", "*.tar.gz")
        file_list = glob(model_file)
        file_list.sort(key=os.path.getctime, reverse=True)
        for file in file_list[retain_cnt:]:
            os.remove(file)
        return file_list

    @staticmethod
    def is_model_file_exists(bot: Text, raise_exc: bool = True):
        try:
            Utility.get_latest_model(bot)
            return True
        except AppException as e:
            logger.exception(e)
            if raise_exc:
                raise AppException("No model trained yet. Please train a model to test")
            return False

    @staticmethod
    def word_list_to_frequency(wordlist):
        wordfreq = [wordlist.count(p) for p in wordlist]
        return dict(list(zip(wordlist, wordfreq)))

    @staticmethod
    def sort_frequency_dict(freqdict):
        aux = [(freqdict[key], key) for key in freqdict]
        aux.sort()
        aux.reverse()
        return aux

    @staticmethod
    def get_imports(path):
        with open(path) as fh:
            root = ast.parse(fh.read(), path)

        for node in ast.iter_child_nodes(root):
            if not (isinstance(node, ast.Import) or isinstance(node, ast.ImportFrom)):
                continue

            for n in node.names:
                yield n.name.split(".")[0]

    @staticmethod
    def validate_smtp(smtp_url: str, port: int):
        try:
            logger.info("validating smtp details")
            smtp = SMTP(timeout=10)
            smtp.connect(smtp_url, port)
            smtp.quit()
            return True
        except Exception as e:
            logger.exception(e)
            return False

    @staticmethod
    def check_is_enabled(sso_type: str, raise_error_is_not_enabled=True):
        """
        Checks if sso login for the sso_type is enabled in system.yaml.
        Valid sso_type: facebook, linkedin, google
        """
        is_enabled = (
            Utility.environment.get("sso", {}).get(sso_type, {}).get("enable", False)
        )
        if not is_enabled and raise_error_is_not_enabled:
            raise AppException(f"{sso_type} login is not enabled")
        return is_enabled

    @staticmethod
    def get_app_properties():
        properties = {
            "sso": {
                "facebook": Utility.check_is_enabled("facebook", False),
                "linkedin": Utility.check_is_enabled("linkedin", False),
                "google": Utility.check_is_enabled("google", False),
            },
            "enable_sso_only": Utility.environment["app"]["enable_sso_only"],
            "enable_apm": Utility.environment.get("apm", {}).get("enable", False),
            "enable_notifications": Utility.environment["notifications"]["enable"],
            "enable_multilingual": Utility.environment["multilingual"]["enable"],
            "validate_trusted_device": Utility.environment["user"][
                "validate_trusted_device"
            ],
            "validate_recaptcha": Utility.environment["security"]["validate_recaptcha"],
            "properties": Utility.environment["properties"],
        }
        return properties

    @staticmethod
    def push_notification(
        channel: Text, event_type: Text, collection: Text, metadata: dict
    ):
        push_server_endpoint = Utility.environment["notifications"]["server_endpoint"]
        push_server_endpoint = urljoin(push_server_endpoint, channel)

        payload = {
            "event_type": event_type,
            "event": {"entity_type": collection, "data": metadata},
        }
        token = Utility.generate_token("push-server@digite.com", 1)
        headers = {"Authorization": token}
        io_loop = asyncio.get_event_loop()
        io_loop.run_until_complete(
            Utility.execute_http_request(
                request_method="POST",
                http_url=push_server_endpoint,
                request_body=payload,
                headers=headers,
            )
        )

    @staticmethod
    def get_slack_team_info(token: Text):
        from slack_sdk.web.client import WebClient
        from slack_sdk.errors import SlackApiError

        try:
            response = WebClient(token).team_info()
            return {
                "id": response.data["team"]["id"],
                "name": response.data["team"]["name"],
            }
        except SlackApiError as e:
            logger.exception(e)
            raise AppException(e)

    @staticmethod
    def validate_channel(channel, config, error, encrypt=True):
        if channel == ChannelTypes.WHATSAPP.value and config.get("bsp_type"):
            Utility.validate_whatsapp_bsp(channel, config, error, encrypt)
        elif channel == ChannelTypes.VOICE.value:
            Utility.validate_voice_provider(config, error, encrypt)
        else:
            Utility.validate_channel_config(channel, config, error, encrypt)

    @staticmethod
    def validate_voice_provider(config, error, encrypt=True):
        provider = config.get("telephony_provider", "twilio")
        voice_providers = Utility.system_metadata.get("voice_channels", {})
        if provider not in voice_providers:
            raise error(f"Invalid telephony provider {provider}")
        provider_params = voice_providers[provider]
        _secret_fields = set(provider_params.get("secret_fields", ["account_sid", "auth_token"]))
        for required_field in provider_params["required_fields"]:
            if required_field not in config:
                raise error(f"Missing {provider_params['required_fields']} all or any in config")
            if encrypt and required_field in _secret_fields:
                config[required_field] = Utility.encrypt_message(config[required_field])
        config["telephony_provider"] = provider
        from kairon.chat.handlers.channels.clients.voice.factory import VoiceProviderFactory
        VoiceProviderFactory.get_provider(provider).normalize_config(config, error, {
            "stt_provider": Utility.system_metadata.get("stt_providers"),
            "tts_provider": Utility.system_metadata.get("tts_providers"),
        })

    @staticmethod
    def validate_channel_config(channel, config, error, encrypt=True):
        if channel == ChannelTypes.VOICE.value:
            Utility.validate_voice_provider(config, error, encrypt)
            return
        if channel not in list(Utility.system_metadata["channels"].keys()):
            raise error(f"Invalid channel type {channel}")
        for required_field in Utility.system_metadata["channels"][channel]["required_fields"]:
            err_msg = f"Missing {Utility.system_metadata['channels'][channel]['required_fields']} all or any in config"
            if required_field not in config:
                raise error(err_msg)
            else:
                if encrypt:
                    config[required_field] = Utility.encrypt_message(config[required_field])

    @staticmethod
    def validate_whatsapp_bsp(channel, config, error, encrypt=True):
        bsp_type = config.get("bsp_type")
        if (
            bsp_type
            and bsp_type
            in Utility.system_metadata["channels"]["whatsapp"][
                "business_providers"
            ].keys()
        ):
            for required_field in Utility.system_metadata["channels"]["whatsapp"][
                "business_providers"
            ][bsp_type]["required_fields"]:
                err_msg = f"Missing {Utility.system_metadata['channels'][channel]['required_fields']} all or any in config"
                if required_field not in config:
                    raise error(err_msg)
                else:
                    if encrypt:
                        config[required_field] = Utility.encrypt_message(
                            config[required_field]
                        )
        else:
            raise error(f"Invalid business service provider type {channel}")

    @staticmethod
    def get_channels():
        result = []
        if Utility.system_metadata.get("channels"):
            result.extend(list(Utility.system_metadata["channels"].keys()))
        if Utility.system_metadata.get("voice_channels"):
            result.append(ChannelTypes.VOICE.value)
        return result

    @staticmethod
    def get_live_agents():
        return list(Utility.system_metadata.get("live_agents", {}).keys())

    @staticmethod
    def validate_live_agent_config(agent_type, config, error):
        if agent_type in list(Utility.system_metadata.get("live_agents", {}).keys()):
            for required_field in Utility.system_metadata["live_agents"][agent_type][
                "required_fields"
            ]:
                if required_field not in config:
                    raise error(
                        f"Missing {Utility.system_metadata['live_agents'][agent_type]['required_fields']} all or any in config"
                    )
        else:
            raise error("Agent system not supported")

    @staticmethod
    def register_telegram_webhook(access_token: str, webhook_url: str):
        api = Utility.system_metadata["channels"]["telegram"]["api"]["url"]
        response = Utility.http_request(
            "GET",
            url=f"{api}/bot{access_token}/setWebhook",
            json_dict={"url": webhook_url},
        )
        response_json = json.loads(response)
        if "error_code" in response_json:
            raise ValidationError(response_json["description"])

    @staticmethod
    def filter_bot_details_for_integration_user(bot: Text, available_bots: dict):
        for bot_details in available_bots["account_owned"]:
            if bot_details["_id"] == bot:
                return {"account_owned": [bot_details], "shared": []}

        for bot_details in available_bots["shared"]:
            if bot_details["_id"] == bot:
                return {"account_owned": [], "shared": [bot_details]}

    @staticmethod
    def verify_privacy_policy_and_terms_consent(accepted_privacy_policy: bool, accepted_terms: bool,
                                                accepted_ai_guidelines: bool):
        missing_consents = []
        if not accepted_privacy_policy:
            missing_consents.append("privacy policy")
        if not accepted_terms:
            missing_consents.append("terms and conditions")
        if not accepted_ai_guidelines:
            missing_consents.append("ai guidelines")

        if missing_consents:
            raise AppException(f"Should be agreed to: {', '.join(missing_consents)}")

    @staticmethod
    def upload_bot_assets_to_s3(bot, asset_type, file_path):
        from kairon.shared.cloud.utils import CloudUtility

        bucket = Utility.environment["storage"]["assets"].get("bucket")
        root_dir = Utility.environment["storage"]["assets"].get("root_dir")
        extension = Path(file_path).suffix
        if extension not in Utility.environment["storage"]["assets"].get(
            "allowed_extensions"
        ):
            raise AppException(
                f'Only {Utility.environment["storage"]["assets"].get("allowed_extensions")} type files allowed'
            )
        output_filename = os.path.join(root_dir, bot, f"{asset_type}{extension}")
        try:
            url = CloudUtility.upload_file(file_path, bucket, output_filename)
            return url, output_filename
        except ClientError as e:
            logger.exception(e)
            raise AppException("File upload failed")

    @staticmethod
    def delete_bot_assets_on_s3(file):
        from kairon.shared.cloud.utils import CloudUtility

        bucket = Utility.environment["storage"]["assets"].get("bucket")
        CloudUtility.delete_file(bucket, file)

    @staticmethod
    def execute_http_request(
        request_method: str,
        http_url: str,
        request_body: Union[dict, list] = None,
        headers: dict = None,
        return_json: bool = True,
        **kwargs,
    ):
        """
        Executes http urls provided.

        :param http_url: HTTP url to be executed
        :param request_method: One of GET, PUT, POST, DELETE
        :param request_body: Request body to be sent with the request
        :param headers: header for the HTTP request
        :param return_json: return api output as json
        :param kwargs:
            timeout: How many seconds to wait for the server to send data before giving up
            validate_status: To validate status_code in response. False by default.
            expected_status_code: 200 by default
            err_msg: error message to be raised in case expected status code not received
            max_retries: Number times we want to retry in case of failure, defaults to 0.
            status_forcelist: status codes for which we want to force retries
            backoff_factor: A backoff factor to apply between attempts after the second try. Defaults to 0.
                            For example, if the backoff_factor is 0.1, then Retry.sleep() will sleep for
                            [0.0s, 0.2s, 0.4s, 0.8s, …] between retries. No backoff will ever be longer than backoff_max.
        :return: dict/response object
        """
        with requests.Session() as session:
            max_retries = kwargs.get("max_retries", 0)
            status_forcelist = kwargs.get("status_forcelist", [104, 502, 503, 504])
            backoff_factor = kwargs.get("backoff_factor", 0)
            retries = Retry(
                total=max_retries,
                backoff_factor=backoff_factor,
                status_forcelist=status_forcelist,
                read=False,
            )
            session.mount("https://", HTTPAdapter(max_retries=retries))
            session.mount("http://", HTTPAdapter(max_retries=retries))
            if not headers:
                headers = {}

            if request_body is None:
                request_body = {}
            try:
                logger.info(f"Event started: {http_url}")
                if request_method.lower() in ["get", "delete"]:
                    response = requests.request(
                        request_method.upper(),
                        http_url,
                        params=request_body,
                        headers=headers,
                        timeout=kwargs.get("timeout"),
                    )
                elif request_method.lower() in ["post", "put", "patch"]:
                    response = session.request(
                        request_method.upper(),
                        http_url,
                        json=request_body,
                        headers=headers,
                        timeout=kwargs.get("timeout"),
                    )
                else:
                    raise AppException("Invalid request method!")
                logger.debug("raw response: " + str(response.text))
                logger.debug("status " + str(response.status_code))
            except (
                requests.exceptions.ConnectTimeout,
                requests.exceptions.ConnectionError,
            ):
                _, _, host, _, _, _, _ = parse_url(http_url)
                raise AppException(f"Failed to connect to service: {host}")
            except Exception as e:
                logger.exception(e)
                raise AppException(f"Failed to execute the url: {str(e)}")

            if kwargs.get("validate_status", False) and response.status_code != kwargs.get(
                "expected_status_code", 200
            ):
                if Utility.check_empty_string(kwargs.get("err_msg")):
                    raise AppException("err_msg cannot be empty")
                error_message = f"{kwargs['err_msg']}{response.reason}"
                try:
                    resp_json = response.json()
                    if resp_json.get("meta"):
                        developer_message = resp_json.get("meta", {}).get("developer_message")
                        error_message = f"{kwargs['err_msg']}{response.reason}: {developer_message}"
                except Exception as e:
                    logger.exception(e)
                    error_message = f"{kwargs['err_msg']}{response.reason}"
                raise AppException(f"{error_message}")

            if return_json:
                response = response.json()

            return response

    @staticmethod
    def get_event_server_url():
        """
        Retrieves event server URL from system.yml
        """
        if Utility.check_empty_string(Utility.environment["events"].get("server_url")):
            raise AppException("Event server url not found")

        return Utility.environment["events"]["server_url"]

    @staticmethod
    def request_event_server(
        event_class: EventClass,
        payload: dict,
        method: Text = "POST",
        is_scheduled: bool = False,
        cron_exp: Text = None,
        timezone: Text = None,
        run_at: Optional[Text] = None
    ):
        """
        Trigger request to event server along with payload.
        """
        event_server_url = Utility.get_event_server_url()
        request_body = {"data": payload, "cron_exp": cron_exp, "timezone": timezone, "run_at": run_at}
        logger.debug(request_body)
        resp = Utility.execute_http_request(
            method,
            urljoin(
                event_server_url,
                f"/api/events/execute/{event_class}?is_scheduled={is_scheduled}",
            ),
            request_body,
            err_msg=f"Failed to trigger {event_class} event: ",
            validate_status=True,
        )
        if not resp["success"]:
            raise AppException(
                f"Failed to trigger {event_class} event: {resp.get('message', '')}"
            )

    @staticmethod
    def delete_scheduled_event(event_id: Text):
        """
        Trigger request to delete scheduled event.
        """
        event_server_url = Utility.get_event_server_url()
        resp = Utility.execute_http_request(
            "DELETE",
            urljoin(event_server_url, f"/api/events/{event_id}"),
            err_msg=f"Failed to delete scheduled event {event_id}: ",
            validate_status=True,
        )
        if not resp["success"]:
            raise AppException(
                f"Failed to delete scheduled event {event_id}: {resp.get('message', '')}"
            )

    @staticmethod
    def validate_recaptcha(recaptcha_response: str = None, remote_ip: str = None):
        secret = Utility.environment["security"].get("recaptcha_secret", None)
        if Utility.check_empty_string(recaptcha_response):
            raise AppException("recaptcha_response is required")
        captcha_verifier = Utility.environment["security"]["recaptcha_url"]
        url = f"{captcha_verifier}?secret={secret}&response={recaptcha_response}"
        if not Utility.check_empty_string(remote_ip):
            url = f"{url}&remoteip={remote_ip}"
        resp = Utility.execute_http_request(
            "POST", url, validate_status=True, err_msg="Failed to validate recaptcha: "
        )
        if not resp["success"]:
            raise AppException("Failed to validate recaptcha")

    @staticmethod
    def validate_recaptcha_response(recaptcha_response: str = None, **kwargs):
        request = kwargs.get("request")
        remote_ip = Utility.get_client_ip(request)
        if Utility.environment["security"]["validate_recaptcha"]:
            Utility.validate_recaptcha(recaptcha_response, remote_ip)

    @staticmethod
    def compare_string_constant_time(val1: str, val2: str):
        if len(val1) != len(val2):
            return False
        result = 0
        for x, y in zip(bytes(val1, "utf-8"), bytes(val2, "utf-8")):
            result |= x ^ y
            if result > 0:
                break
        return True if result == 0 else False

    @staticmethod
    def compare_terms_and_policy_version(user_activity_log):
        if user_activity_log:
            terms_and_policy_version = float(user_activity_log.get("data", {}).get("terms_and_policy_version"))
            accepted_privacy_policy = user_activity_log.get("data", {}).get("accepted_privacy_policy")
            accepted_terms = user_activity_log.get("data", {}).get("accepted_terms")
            accepted_ai_guidelines = user_activity_log.get("data", {}).get("accepted_ai_guidelines")
            latest_terms_and_policy_version = float(Utility.environment["app"]["terms_and_policy_version"])

            version_outdated = latest_terms_and_policy_version > terms_and_policy_version
            need_to_accept_any = not (accepted_privacy_policy and accepted_terms and accepted_ai_guidelines)

            show_updated_terms_and_policy = version_outdated or need_to_accept_any
        else:
            user_activity_log = {
                "data": {
                    "accepted_terms": False,
                    "accepted_privacy_policy": False,
                    "accepted_ai_guidelines": False
                }
            }
            show_updated_terms_and_policy = True
        return user_activity_log, show_updated_terms_and_policy

    @staticmethod
    def validate_domain(request, config):
        if not Utility.validate_request(request, config):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Domain not registered for kAIron client",
                headers={"WWW-Authenticate": "Bearer"},
            )

        config["config"].pop("whitelist")
        return config

    @staticmethod
    def validate_request(request, config):
        """
        This API validate request for whitelisted domains,
        return false if request is from non listed domain

        :param request HTTP request
        :param config chat-client-config

        :return boolean
        """
        from urllib.parse import urlparse

        http_referer = (
            request.headers.get("HTTP_REFERER")
            if request.headers.get("HTTP_REFERER") is not None
            else request.headers.get("referer")
        )
        white_listed_domain = (
            config["white_listed_domain"]
            if config.get("white_listed_domain") is not None
            else ["*"]
        )

        if "*" in white_listed_domain:
            return True
        referrer_domain = urlparse(http_referer).netloc
        for domain in white_listed_domain:
            if Utility.compare_string_constant_time(referrer_domain, domain):
                return True
        return False

    @staticmethod
    def decrypt_action_parameter(param: Dict):
        if (
            param["encrypt"] is True
            and param["parameter_type"] == ActionParameterType.value.value
        ):
            if not Utility.check_empty_string(param["value"]):
                param["value"] = Utility.decrypt_message(param["value"])

    @staticmethod
    def create_mongo_client(config: Dict=None):
        if not config:
            config = Utility.get_local_db()
        if Utility.environment["env"] == "test":
            from mongomock import MongoClient

            return MongoClient(
                host=config['host'],
                username=config.get('username'),
                password=config.get('password'),
                authSource=config['options'].get("authSource") if config['options'].get("authSource") else "admin"
            )
        else:
            from pymongo import MongoClient
            return MongoClient(host=config['host'],
                               username=config.get('username'),
                               password=config.get('password'),
                               authSource=config['options'].get("authSource") if config['options'].get("authSource") else "admin")

    @staticmethod
    def get_masked_value(value: Text):
        unmasked_char_cnt = Utility.environment["security"]["unmasked_char_count"]
        unmasked_char_strategy = Utility.environment["security"][
            "unmasked_char_strategy"
        ]
        if Utility.check_empty_string(value):
            masked_value = value
        elif len(value) <= 4:
            masked_value = "*" * len(value)
        else:
            str_len = len(value)
            mask = "*" * (str_len - unmasked_char_cnt)
            if unmasked_char_strategy == MaskingStrategy.from_left.value:
                masked_value = f"{value[:unmasked_char_cnt]}{mask}"
            elif unmasked_char_strategy == MaskingStrategy.from_right.value:
                masked_value = f"{mask}{value[(str_len - unmasked_char_cnt):]}"
            else:
                masked_value = "*" * str_len

        return masked_value

    @staticmethod
    def is_reserved_keyword(keyword: Text):
        return keyword in {KAIRON_TWO_STAGE_FALLBACK}.union(SYSTEM_TRIGGERED_UTTERANCES)

    @staticmethod
    def is_valid_action_name(name: Text, bot: Text, document: Document):
        from kairon.shared.actions.data_objects import Actions
        from kairon.shared.actions.data_objects import HttpActionConfig
        from kairon.shared.actions.data_objects import EmailActionConfig

        if Utility.is_reserved_keyword(name):
            raise AppException(f"{name} is a reserved keyword")
        if name.startswith("utter_"):
            raise AppException("Action name cannot start with utter_")
        q_filter = {
            "name__iexact": name,
            "bot": bot,
            "status": True,
            "exp_message": "Action exists!",
        }
        Utility.is_exist(Actions, **q_filter)
        if document in {HttpActionConfig, EmailActionConfig}:
            q_filter.pop("name__iexact")
            q_filter["action_name__iexact"] = name
        Utility.is_exist(document, **q_filter)

    @staticmethod
    def validate_enable_sso_only():
        if Utility.environment["app"]["enable_sso_only"]:
            raise AppException("This feature is disabled")

    @staticmethod
    def retrieve_gpt_response(resp):
        if resp and resp.get("choices") and resp["choices"][0].get("text"):
            return resp["choices"][0]["text"]

    @staticmethod
    def read_faq(faq_file: Union[Text, UploadFile]):
        """
        Reads the file from a path or Uploaded file.
        :param faq_file: Text Path/File
        :return: Dataframe of the file.
        """
        filename = faq_file
        data = faq_file
        if isinstance(faq_file, UploadFile):
            filename = faq_file.filename
            data = faq_file.file
        if Path(filename).suffix == ".csv":
            df = pd.read_csv(data, encoding="utf8", sep=",")
        elif Path(filename).suffix == ".xlsx":
            df = pd.read_excel(data, engine="openpyxl", sheet_name=0)
        else:
            raise AppException("Invalid file type!")
        df = df.fillna("")
        df.columns = map(str.lower, df.columns)
        return df

    @staticmethod
    def save_faq_training_files(bot: Text, faq_file: File):
        """
        Saves uploaded faq file in bot data home directory.
        :param bot: bot id
        :param faq_file: Uploaded faq file.
        :return: Path of uploaded faq file.
        """
        bot_data_home_dir = os.path.join("training_data", bot)
        Utility.make_dirs(bot_data_home_dir)
        file_name = os.path.join(bot_data_home_dir, faq_file.filename)
        faq_file.file.seek(0)
        faq_file_bytes = faq_file.file.read()
        Utility.write_to_file(file_name, faq_file_bytes)
        return bot_data_home_dir

    @staticmethod
    def validate_faq_training_file(faq_file: File):
        """
        Validates whether faq file is in supported format.
        Also it should not be empty and must contain required column names.

        :param faq_file: Uploaded faq file.
        :return:
        """
        if not faq_file or Path(faq_file.filename).suffix not in {".csv", ".xlsx"}:
            raise AppException(
                "Invalid file type! Only csv and xlsx files are supported."
            )

        if Path(faq_file.filename).suffix == ".csv":
            df = pd.read_csv(faq_file.file, encoding="utf8", sep=",")
        else:
            df = pd.read_excel(faq_file.file, engine="openpyxl", sheet_name=0)

        if df.empty:
            raise AppException("No data found in the file!")
        df.columns = map(str.lower, df.columns)
        columns = set(df.columns)
        required_headers = {"questions", "answer"}
        if not required_headers.issubset(columns):
            raise AppException(
                f"Required columns {required_headers} not present in file."
            )

    @staticmethod
    def convert_utcdate_with_timezone(utcdatetime, datetimezone, date_format):
        zone = tz.gettz(datetimezone)
        utc_locale = (
            utcdatetime.replace(tzinfo=pytz.utc).astimezone(zone).strftime(date_format)
        )
        utc_locale_datetime = datetime.strptime(utc_locale, date_format)
        return utc_locale_datetime

    @staticmethod
    def sanitise_data(value: Text):
        if Utility.check_empty_string(value):
            raise AppException("Value can not be empty")
        return html.escape(value)

    @staticmethod
    def verify_email(email: Text):
        from kairon.shared.verification.email import EmailVerficationFactory

        if Utility.environment["verify"]["email"]["enable"]:
            ver = EmailVerficationFactory.get_instance()
            if not ver.verify(email):
                raise AppException("Invalid or disposable Email!")

    @staticmethod
    def get_llms():
        from kairon.shared.admin.data_objects import LLMMetadata
        from mongoengine.connection import ConnectionFailure

        try:
            providers = LLMMetadata.objects.distinct("provider")
            return providers or ["openrouter", "openai", "anthropic"]
        except ConnectionFailure:
            return ["openrouter", "openai", "anthropic"]

    @staticmethod
    def get_bot_llm_provider(bot: str) -> str:
        from kairon.shared.data.data_objects import BotSettings
        settings = BotSettings.objects(bot=bot).only("llm_settings").first()
        if settings and settings.llm_settings and settings.llm_settings.provider:
            return settings.llm_settings.provider
        return DEFAULT_LLM

    @staticmethod
    def get_default_llm_hyperparameters():
        return Utility.get_llm_hyperparameters(DEFAULT_LLM)

    @staticmethod
    def get_llm_hyperparameters(llm_type):
        from kairon.shared.admin.data_objects import LLMMetadata

        metadata = LLMMetadata.objects(provider=llm_type).first()
        if not metadata:
            raise AppException(
                f"Could not find any hyperparameters for {llm_type} LLM."
            )

        hyperparameters = {}
        for key, value in metadata.properties.items():
            hyperparameters[key] = value["default"]

        return hyperparameters

    @staticmethod
    def validate_llm_hyperparameters(hyperparameters: dict, llm_type: str, bot: str, exception_class):
        from jsonschema_rs import validator_for, ValidationError as JValidationError
        from kairon.shared.llm.processor import LLMProcessor
        from kairon.shared.admin.data_objects import LLMMetadata
        import json

        metadata = LLMMetadata.objects(provider=llm_type).first()
        if not metadata:
            raise exception_class(f"LLM metadata not found for provider: {llm_type}")

        schema = {
            "$schema": metadata.schema,
            "type": metadata.type,
            "description": metadata.description,
            "properties": json.loads(json.dumps(metadata.properties)),
        }

        models_list = LLMProcessor.get_llm_metadata(bot, llm_type)
        schema["properties"]["model"]["enum"] = models_list

        try:
            validator = validator_for(schema)
            validator.validate(hyperparameters)
        except JValidationError as e:
            message = f"{e.instance_path}: {e.message}"
            raise exception_class(message)

    @staticmethod
    async def validate_prompt_request(req: Request):
        from kairon.api.models import PromptActionConfigRequest

        bot = req.path_params.get("bot")
        body_obj = await req.json()
        body_obj["bot"] = bot


        try:
            prompt_config = PromptActionConfigRequest(**body_obj)
            return prompt_config
        except PValidationError as e:
            errors = []
            for err in e.errors():
                loc = tuple(err.get("loc") or ())
                errors.append({**err, "loc": ("body",) + loc})
            raise RequestValidationError(errors, body=body_obj)

    @staticmethod
    def create_uuid_from_string(val: str):
        hex_string = hashlib.md5(val.encode("UTF-8")).hexdigest()
        return uuid.UUID(hex=hex_string).__str__()

    @staticmethod
    def validate_kairon_faq_llm_prompts(llm_prompts: List, exception_class):
        system_prompt_count = 0
        history_prompt_count = 0
        for prompt in llm_prompts:
            if (
                prompt["type"] == LlmPromptType.system.value
                and prompt["source"] != LlmPromptSource.static.value
            ):
                raise exception_class("System prompt must have static source!")
            if (
                Utility.check_empty_string(prompt.get("data"))
                and prompt["source"] == LlmPromptSource.action.value
            ):
                raise exception_class("Data must contain action name!")
            if (
                Utility.check_empty_string(prompt.get("data"))
                and prompt["source"] == LlmPromptSource.slot.value
            ):
                raise exception_class("Data must contain slot name!")
            if Utility.check_empty_string(prompt.get("name")):
                raise exception_class("Name cannot be empty!")
            if (
                Utility.check_empty_string(prompt.get("data"))
                and prompt["source"] == LlmPromptSource.static.value
            ):
                raise exception_class("data is required for static prompts!")
            if (
                Utility.check_empty_string(prompt.get("data"))
                and prompt["source"] == LlmPromptSource.bot_content.value
            ):
                raise exception_class(
                    "Data must contain collection name is required for bot content prompts!"
                )
            if (
                prompt["type"] == LlmPromptType.query.value
                and prompt["source"] != LlmPromptSource.static.value
            ):
                raise exception_class("Query prompt must have static source!")
            if prompt.get("type") == LlmPromptType.system.value:
                system_prompt_count += 1
            elif prompt.get("source") == LlmPromptSource.history.value:
                history_prompt_count += 1
        if system_prompt_count > 1:
            raise exception_class("Only one system prompt can be present!")
        if system_prompt_count == 0:
            raise exception_class("System prompt is required!")
        if history_prompt_count > 1:
            raise exception_class("Only one history source can be present!")

    @staticmethod
    def validate_data(form_data):
        """
        Validates the first name and last name of the user while booking a demo.
        :param form_data: Form data containing first name and last name
        :return: None
        """
        first_name = form_data.data.get("first_name", "").strip()
        last_name = form_data.data.get("last_name", "").strip()

        is_first_valid = Utility.special_match(first_name, search=RE_ALPHA_NUM)
        is_last_valid = Utility.special_match(last_name, search=RE_ALPHA_NUM)

        if not is_first_valid or not is_last_valid:
            raise AppException("First name and last name can only contain letters, numbers, spaces and underscores.")

    @staticmethod
    def normalize_types(obj):
        if isinstance(obj, bson.Int64):
            return int(obj)
        elif isinstance(obj, bson.Decimal128):
            return float(obj.to_decimal())
        elif isinstance(obj, bson.ObjectId):
            return str(obj)
        elif isinstance(obj, (date, datetime)):
            return obj.isoformat()
        elif isinstance(obj, uuid.UUID):
            return str(obj)
        elif isinstance(obj, (bytes, bytearray)):
            return obj.decode("utf-8", errors="ignore")
        elif isinstance(obj, dict):
            return {k: Utility.normalize_types(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [Utility.normalize_types(v) for v in obj]
        return obj

    @staticmethod
    def get_client_ip(request):
        if request.headers.get("X-Forwarded-For"):
            client_ip = request.headers.get("X-Forwarded-For")
        elif request.headers.get("X-Real-IP"):
            client_ip = request.headers.get("X-Real-IP")
        else:
            if request.client:
                client_ip = request.client.host
            else:
                client_ip = None
        if client_ip:
            if ":" in client_ip:
                client_ip = client_ip.split(":")[0].strip()
        return client_ip

    @staticmethod
    def is_picklable_for_mongo(obj):
        """
        Checks whether an object is picklable by mongodb.
        """
        try:
            bson.encode(obj)
            return True
        except InvalidDocument as e:
            logger.exception(e)
            return False

    @staticmethod
    def delete_documents(document: Document, user: str = "System"):
        """
        delete the given document, main purpose of this api is set current user and maintain in auditlog.
        if user is not provided 'System' user will be passed.
        """
        if document:
            document["user"] = user
            document.delete()

    @staticmethod
    def string_to_list(dilim_sep_string: str, delimilter: str = ",") -> List[str]:
        """
        Convert comma separated string to list
        """
        if not dilim_sep_string:
            return []
        return [item.strip() for item in dilim_sep_string.split(delimilter) if item.strip()]

    @staticmethod
    def load_billablebots_onstartup():
        from kairon.chat.agent_processor import AgentProcessor
        from kairon.shared.data.data_objects import BotSettings
        bot_list = BotSettings.objects(is_billed=True).only("bot")
        logger.info(f"Total number of billable bots {len(bot_list)}")
        for botObj in bot_list:
            try:
                AgentProcessor.reload(botObj.bot)
                logger.info(f"Model loaded onStartup for botid: {botObj.bot}")
            except Exception as ex:
                logger.exception(f"Failure while loadig model: {ex}")

    @staticmethod
    def guess_media_extension(mime_type: str, allowed_extensions: list = None) -> str:
            """
            Guess a file extension (with leading dot) for a media mime type.

            `mimetypes.guess_extension` returns None for mime types carrying parameters, e.g. the
            WhatsApp voice note type `audio/ogg; codecs=opus`, which left voice notes without an extension.
            Parameters are stripped and common WhatsApp audio/video types are mapped explicitly.
            """

            media_extensions = {
                    "audio/ogg": ".ogg",
                    "audio/opus": ".ogg",
                    "audio/amr": ".amr",
                    "audio/aac": ".aac",
                    "audio/mpeg": ".mp3",
                    "audio/mp3": ".mp3",
                    "audio/mp4": ".m4a",
                    "audio/x-m4a": ".m4a",
                    "audio/wav": ".wav",
                    "audio/x-wav": ".wav",
                    "video/3gpp": ".3gp",
                }
            base_type = (mime_type or "").split(";")[0].strip().lower()
            extension = media_extensions.get(base_type) or mimetypes.guess_extension(base_type) or ""

            if allowed_extensions is None:
                allowed_extensions = Utility.environment["storage"]["user_media"].get("allowed_extensions", [])
            allowed = {e.lower() for e in allowed_extensions}

            ogg_family = (".ogg", ".oga", ".opus")
            if extension in ogg_family and extension not in allowed:
                for alt in ogg_family:
                    if alt in allowed:
                        return alt
            return extension


    @staticmethod
    def convert_image_format(image_bytes: bytes, input_format: str, output_format: str, quality: int = 95) -> bytes:
        """
        Converts an image from one format to another using Pillow.

        :param image_bytes: The original image in bytes.
        :param input_format: Original format (e.g., 'jpg', 'png').
        :param output_format: Target format (e.g., 'jpeg', 'png').
        :param quality: Optional quality parameter for lossy formats like JPEG.
        :return: Converted image bytes.
        """
        try:
            img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
            buffer = io.BytesIO()
            img.save(buffer, format=output_format.upper(), quality=quality)
            logger.info(f"Converted image from {input_format} to {output_format}")
            return buffer.getvalue()
        except Exception as e:
            logger.warning(f"Image conversion {input_format} → {output_format} failed: {e}")
            return image_bytes

class StoryValidator:
    @staticmethod
    def get_graph(steps: List) -> DiGraph:
        graph = DiGraph()
        vertices = {}
        for story_step in steps:
            vertices[story_step["step"]["node_id"]] = KaironStoryStep(
                story_step["step"]["name"],
                story_step["step"]["type"],
                story_step["step"]["node_id"],
                story_step["step"].get("value"),
            )
        for story_step in steps:
            story_step_object = vertices[story_step["step"]["node_id"]]
            for connected_story_step in story_step["connections"] or []:
                if connected_story_step["node_id"] in vertices.keys():
                    connection_object = vertices[connected_story_step["node_id"]]
                else:
                    connection_object = KaironStoryStep(
                        connected_story_step["name"],
                        connected_story_step["type"],
                        connected_story_step["node_id"],
                    )
                graph.add_edge(story_step_object, connection_object)
        return graph

    @staticmethod
    def get_leaf_nodes(story_graph: DiGraph):
        return [
            node for node in story_graph.nodes() if story_graph.out_degree(node) == 0
        ]

    @staticmethod
    def get_source_node(story_graph: DiGraph):
        return [x for x in story_graph.nodes() if story_graph.in_degree(x) == 0]

    @staticmethod
    def validate_steps(steps: List, flow_metadata: List):
        story_graph = StoryValidator.get_graph(steps)
        leaf_nodes = StoryValidator.get_leaf_nodes(story_graph)
        leaf_node_ids = [value.node_id for value in leaf_nodes]
        source = StoryValidator.get_source_node(story_graph)

        if not is_connected(Graph(story_graph)):
            raise AppException("All steps must be connected!")

        if len(source) > 1:
            raise AppException("Story cannot have multiple sources!")

        if source[0].step_type != StoryStepType.intent:
            raise AppException("First step should be an intent")

        if recursive_simple_cycles(story_graph):
            raise AppException("Story cannot contain cycle!")

        for story_node in story_graph.nodes():
            if story_node.step_type == "INTENT":
                if [
                    successor
                    for successor in story_graph.successors(story_node)
                    if successor.step_type == "INTENT"
                ]:
                    raise AppException(
                        "Intent should be followed by an Action or Slot type event"
                    )
                if len(list(story_graph.successors(story_node))) > 1:
                    raise AppException(
                        "Intent can only have one connection of action type or slot type"
                    )
                if [
                    successor
                    for successor in story_graph.successors(story_node)
                    if successor.step_type == "STOP_FLOW_ACTION"
                ]:
                    raise AppException("STOP_FLOW_ACTION cannot be a successor of an intent!")
            if story_node.step_type == "SLOT" and story_node.value:
                if story_node.value is not None and not isinstance(
                    story_node.value, (str, int, bool)
                ):
                    raise ValidationError(
                        "slot values in multiflow story must be either None or of type int, str or boolean"
                    )
            if story_node.step_type != "SLOT" and story_node.value is not None:
                raise ValidationError(
                    "Value is allowed only for slot events in multiflow story"
                )
            if story_node.step_type == "SLOT" and story_node.node_id in leaf_node_ids:
                raise AppException("Slots cannot be leaf nodes!")
            if story_node.step_type == "INTENT" and story_node.node_id in leaf_node_ids:
                raise AppException("Leaf nodes cannot be intent")
            if story_node.step_type == "STOP_FLOW_ACTION" and story_node.node_id not in leaf_node_ids:
                raise AppException("STOP_FLOW_ACTION should be a leaf node!")
        if flow_metadata:
            for value in flow_metadata:
                if value.get("flow_type") == "RULE":
                    if any(leaf.node_id == value.get("node_id") for leaf in leaf_nodes):
                        paths = list(
                            all_simple_paths(
                                story_graph,
                                source[0],
                                next(
                                    leaf
                                    for leaf in leaf_nodes
                                    if leaf.node_id == value.get("node_id")
                                ),
                            )
                        )
                        if any(
                            len(
                                [
                                    node.step_type
                                    for node in path
                                    if node.step_type == "INTENT"
                                ]
                            )
                            > 1
                            for path in paths
                        ):
                            raise AppException(
                                "Path tagged as RULE can have only one intent!"
                            )
            if any(value["node_id"] not in leaf_node_ids for value in flow_metadata):
                raise ValidationError("Only leaf nodes can be tagged with a flow")

    @staticmethod
    def validate_multiflow_story_steps_file_validator(steps: list, metadata: list):
        errors = []
        story_graph = StoryValidator.get_graph(steps)
        leaf_nodes = StoryValidator.get_leaf_nodes(story_graph)
        leaf_node_ids = [value.node_id for value in leaf_nodes]
        source = StoryValidator.get_source_node(story_graph)

        if not is_connected(Graph(story_graph)):
            errors.append("All steps must be connected!")

        if len(source) > 1:
            errors.append("Story cannot have multiple sources!")

        if source[0].step_type != StoryStepType.intent:
            errors.append("First step should be an intent")

        if recursive_simple_cycles(story_graph):
            errors.append("Story cannot contain cycle!")

        for story_node in story_graph.nodes():
            if story_node.step_type == "INTENT":
                if [
                    successor
                    for successor in story_graph.successors(story_node)
                    if successor.step_type == "INTENT"
                ]:
                    errors.append(
                        "Intent should be followed by an Action or Slot type event"
                    )
                if len(list(story_graph.successors(story_node))) > 1:
                    errors.append(
                        "Intent can only have one connection of action type or slot type"
                    )
            if story_node.step_type == "SLOT" and story_node.value:
                if story_node.value is not None and not isinstance(
                    story_node.value, (str, int, bool)
                ):
                    errors.append(
                        "slot values in multiflow story must be either None or of type int, str or boolean"
                    )
            if story_node.step_type != "SLOT" and story_node.value is not None:
                errors.append(
                    "Value is allowed only for slot events in multiflow story"
                )
            if story_node.step_type == "SLOT" and story_node.node_id in leaf_node_ids:
                errors.append("Slots cannot be leaf nodes!")
            if story_node.step_type == "INTENT" and story_node.node_id in leaf_node_ids:
                errors.append("Leaf nodes cannot be intent")
        if metadata:
            for value in metadata:
                if value.get("flow_type") == "RULE":
                    if any(leaf.node_id == value.get("node_id") for leaf in leaf_nodes):
                        paths = list(
                            all_simple_paths(
                                story_graph,
                                source[0],
                                next(
                                    leaf
                                    for leaf in leaf_nodes
                                    if leaf.node_id == value.get("node_id")
                                ),
                            )
                        )
                        if any(
                            len(
                                [
                                    node.step_type
                                    for node in path
                                    if node.step_type == "INTENT"
                                ]
                            )
                            > 1
                            for path in paths
                        ):
                            errors.append(
                                "Path tagged as RULE can have only one intent!"
                            )
            if any(value["node_id"] not in leaf_node_ids for value in metadata):
                errors.append("Only leaf nodes can be tagged with a flow")
        return errors

    @staticmethod
    def create_multiflow_story_graphs(multiflow_stories: dict):
        graphs = []
        if multiflow_stories:
            for events in multiflow_stories["multiflow_story"]:
                graph = StoryValidator.get_graph(events["events"])
                graphs.append(graph)
            return graphs

    @staticmethod
    def get_names_for_events(graph: DiGraph, step_type: str):
        name = set()
        for story_node in graph.nodes():
            if story_node.step_type == step_type:
                name.add(story_node.name)
        return name

    @staticmethod
    def get_step_name_for_multiflow_stories(story_graph: list, step_type: str):
        name = set()
        for graph in story_graph:
            events = StoryValidator.get_names_for_events(graph, step_type)
            name.update(events)
        return name


class MailUtility:
    @staticmethod
    async def format_and_send_mail(
        mail_type: str, email: str, first_name: str, url: str = None, **kwargs
    ):
        mail_actions_dict = {
            "password_reset": MailUtility.__handle_password_reset,
            "password_reset_unverified": MailUtility.__handle_password_reset_unverified,
            "password_reset_confirmation": MailUtility.__handle_password_reset_confirmation,
            "verification": MailUtility.__handle_verification,
            "verification_confirmation": MailUtility.__handle_verification_confirmation,
            "add_member": MailUtility.__handle_add_member,
            "add_member_confirmation": MailUtility.__handle_add_member_confirmation,
            "update_role_member_mail": MailUtility.__handle_update_role_member_mail,
            "update_role_owner_mail": MailUtility.__handle_update_role_owner_mail,
            "transfer_ownership_mail": MailUtility.__handle_transfer_ownership_mail,
            "password_generated": MailUtility.__handle_password_generated,
            "untrusted_login": MailUtility.__handle_untrusted_login,
            "add_trusted_device": MailUtility.__handle_add_trusted_device,
            "book_a_demo": MailUtility.__handle_book_a_demo,
            "member_left_bot": MailUtility.__handle_member_left_bot,
            "catalog_sync_status": MailUtility.__handle_catalog_sync_status,
            "action_failure": MailUtility.__handle_action_failure
        }
        base_url = kwargs.get("base_url")
        if not base_url:
            base_url = Utility.environment["app"]["frontend_url"]

        if not mail_actions_dict.get(mail_type):
            logger.debug("Skipping sending mail as no template found for the mail type")
            return
        body, subject = mail_actions_dict[mail_type](
            first_name=first_name, url=url, **kwargs
        )
        body = body.replace("FIRST_NAME", first_name)
        body = body.replace("USER_EMAIL", email)
        if url:
            body = body.replace("VERIFICATION_LINK", url)

        if base_url:
            body = body.replace("BASE_URL", base_url)
        await MailUtility.validate_and_send_mail(email, subject, body)

    @staticmethod
    async def validate_and_send_mail(email: str, subject: str, body: str):
        """
        Used to validate the parameters of the mail to be sent

        :param email: email id of the recipient
        :param subject: subject of the mail
        :param body: body or message of the mail
        :return: None
        """
        if isinstance(mail_check(email), ValidationFailure):
            raise AppException("Please check if email is valid")

        if Utility.check_empty_string(subject) or Utility.check_empty_string(body):
            raise ValidationError(
                "Subject and body of the mail cannot be empty or blank space"
            )
        await MailUtility.trigger_smtp(email, subject, body)

    @staticmethod
    async def trigger_smtp(email: str, subject: str, body: str, content_type="html"):
        """
        Sends an email to the mail id of the recipient

        :param email: the mail id of the recipient
        :param subject: the subject of the mail
        :param body: the body of the mail
        :param content_type: "plain" or "html" content
        :return: None
        """
        await MailUtility.trigger_email(
            [email],
            subject,
            body,
            content_type=content_type,
            smtp_url=Utility.email_conf["email"]["sender"]["service"],
            smtp_port=Utility.email_conf["email"]["sender"]["port"],
            sender_email=Utility.email_conf["email"]["sender"]["email"],
            smtp_userid=Utility.email_conf["email"]["sender"]["userid"],
            smtp_password=Utility.email_conf["email"]["sender"]["password"],
            tls=True,
        )

    @staticmethod
    async def trigger_email(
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
        smtp = SMTP(smtp_url, port=smtp_port, timeout=10)
        smtp.connect(smtp_url, smtp_port)
        if tls:
            smtp.starttls()
        smtp.login(smtp_userid if smtp_userid else sender_email, smtp_password)
        from_addr = sender_email
        body = MIMEText(body, content_type)
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = from_addr
        msg["To"] = ",".join(email)
        msg.attach(body)
        smtp.sendmail(from_addr, email, msg.as_string())
        smtp.quit()

    @staticmethod
    def __handle_password_reset(**kwargs):
        first_name = kwargs.get("first_name")
        body = Utility.email_conf["email"]["templates"]["password_reset"]
        body = body.replace("FIRST_NAME", first_name.capitalize())
        subject = Utility.email_conf["email"]["templates"]["password_reset_subject"]
        return body, subject

    @staticmethod
    def __handle_password_reset_unverified(**kwargs):
        first_name = kwargs.get("first_name")
        body = Utility.email_conf["email"]["templates"]["password_reset_unverified"]
        body = body.replace("FIRST_NAME", first_name.capitalize())
        subject = Utility.email_conf["email"]["templates"]["password_reset_unverified_subject"]
        return body, subject

    @staticmethod
    def __handle_password_reset_confirmation(**kwargs):
        body = Utility.email_conf["email"]["templates"]["password_reset_confirmation"]
        subject = Utility.email_conf["email"]["templates"]["password_changed_subject"]
        return body, subject

    @staticmethod
    def __handle_verification(**kwargs):
        first_name = kwargs.get("first_name")
        body = Utility.email_conf["email"]["templates"]["verification"]
        body = body.replace("FIRST_NAME", first_name.capitalize())
        subject = Utility.email_conf["email"]["templates"]["confirmation_subject"]
        return body, subject

    @staticmethod
    def __handle_verification_confirmation(**kwargs):
        first_name = kwargs.get("first_name")
        body = Utility.email_conf["email"]["templates"]["verification_confirmation"]
        body = body.replace("FIRST_NAME", first_name.capitalize())
        subject = Utility.email_conf["email"]["templates"]["confirmed_subject"]
        return body, subject

    @staticmethod
    def __handle_catalog_sync_status(**kwargs):
        bot = kwargs.get("bot")
        executionID = kwargs.get("executionID")
        sync_status = kwargs.get("sync_status")
        message = kwargs.get("message")

        body = Utility.email_conf["email"]["templates"]["catalog_sync_status"]

        body = body.replace("BOT_ID", bot)
        body = body.replace("EXECUTION_ID", executionID)
        body = body.replace("SYNC_STATUS", sync_status)
        body = body.replace("MESSAGE", message)
        subject = Utility.email_conf["email"]["templates"]["catalog_sync_status_subject"]
        return body, subject

    @staticmethod
    def __handle_add_member(**kwargs):
        first_name = kwargs.get("first_name")
        url = kwargs.get("url")
        body = Utility.email_conf["email"]["templates"]["add_member_invitation"]
        body = body.replace("INVITED_PERSON_NAME", kwargs.get("accessor_name", "buddy"))
        body = body.replace("BOT_NAME", kwargs.get("bot_name", ""))
        body = body.replace("BOT_OWNER_NAME", first_name.capitalize())
        body = body.replace("ACCESS_TYPE", kwargs.get("role", ""))
        body = body.replace("ACCESS_URL", url)
        subject = Utility.email_conf["email"]["templates"]["add_member_subject"]
        subject = subject.replace("BOT_NAME", kwargs.get("bot_name", ""))
        return body, subject

    @staticmethod
    def __handle_add_member_confirmation(**kwargs):
        body = Utility.email_conf["email"]["templates"]["add_member_confirmation"]
        body = body.replace("BOT_NAME", kwargs.get("bot_name", ""))
        body = body.replace("ACCESS_TYPE", kwargs.get("role", ""))
        body = body.replace("INVITED_PERSON_NAME", kwargs.get("accessor_name", "buddy").capitalize())
        subject = Utility.email_conf["email"]["templates"][
            "add_member_confirmation_subject"
        ]
        subject = subject.replace(
            "INVITED_PERSON_NAME", kwargs.get("accessor_name", "buddy").capitalize()
        )
        return body, subject

    @staticmethod
    def __handle_update_role_member_mail(**kwargs):
        first_name = kwargs.get("first_name")
        body = Utility.email_conf["email"]["templates"]["update_role"]
        body = body.replace(
            "MAIL_BODY_HERE",
            Utility.email_conf["email"]["templates"]["update_role_member_mail_body"],
        )
        body = body.replace("BOT_NAME", kwargs.get("bot_name", ""))
        body = body.replace("NEW_ROLE", kwargs.get("new_role", ""))
        body = body.replace("STATUS", kwargs.get("status", ""))
        body = body.replace("ACCESS_TYPE", kwargs.get("new_role", ""))
        body = body.replace("MODIFIER_NAME", kwargs.get("modifier_name", "").capitalize())
        body = body.replace("FIRST_NAME", first_name.capitalize())
        subject = Utility.email_conf["email"]["templates"]["update_role_subject"]
        subject = subject.replace("BOT_NAME", kwargs.get("bot_name", ""))
        return body, subject

    @staticmethod
    def __handle_update_role_owner_mail(**kwargs):
        first_name = kwargs.get("first_name")
        body = Utility.email_conf["email"]["templates"]["update_role"]
        body = body.replace(
            "MAIL_BODY_HERE",
            Utility.email_conf["email"]["templates"]["update_role_owner_mail_body"],
        )
        body = body.replace("MEMBER_EMAIL", kwargs.get("member_email", ""))
        body = body.replace("BOT_NAME", kwargs.get("bot_name", ""))
        body = body.replace("NEW_ROLE", kwargs.get("new_role", ""))
        body = body.replace("STATUS", kwargs.get("status", ""))
        body = body.replace("MODIFIER_NAME", first_name.capitalize())
        body = body.replace("FIRST_NAME", kwargs.get("owner_name", "").capitalize())
        subject = Utility.email_conf["email"]["templates"]["update_role_subject"]
        subject = subject.replace("BOT_NAME", kwargs.get("bot_name", ""))
        return body, subject

    @staticmethod
    def __handle_transfer_ownership_mail(**kwargs):
        first_name = kwargs.get("first_name")
        body = Utility.email_conf["email"]["templates"]["update_role"]
        body = body.replace(
            "MAIL_BODY_HERE",
            Utility.email_conf["email"]["templates"]["transfer_ownership_mail_body"],
        )
        body = body.replace("MEMBER_EMAIL", kwargs.get("new_owner_mail", ""))
        body = body.replace("BOT_NAME", kwargs.get("bot_name", ""))
        body = body.replace("NEW_ROLE", kwargs.get("new_role", ""))
        body = body.replace("MODIFIER_NAME", first_name.capitalize())
        subject = Utility.email_conf["email"]["templates"]["update_role_subject"]
        subject = subject.replace("BOT_NAME", kwargs.get("bot_name", ""))
        return body, subject

    @staticmethod
    def __handle_password_generated(**kwargs):
        body = Utility.email_conf["email"]["templates"]["password_generated"]
        body = body.replace("PASSWORD", kwargs.get("password", ""))
        subject = Utility.email_conf["email"]["templates"]["password_generated_subject"]
        return body, subject

    @staticmethod
    def __handle_untrusted_login(**kwargs):
        url = kwargs.get("url")
        geo_location = ""
        reset_password_url = Utility.email_conf["app"]["url"] + "/reset_password"
        body = Utility.email_conf["email"]["templates"]["untrusted_login"]
        for key, value in kwargs.items():
            geo_location = f"{geo_location}<li>{key}: {value}</li>"
        body = body.replace("GEO_LOCATION", geo_location)
        body = body.replace("TRUST_DEVICE_URL", url)
        body = body.replace("RESET_PASSWORD_URL", reset_password_url)
        subject = Utility.email_conf["email"]["templates"]["untrusted_login_subject"]
        return body, subject

    @staticmethod
    def __handle_add_trusted_device(**kwargs):
        geo_location = ""
        body = Utility.email_conf["email"]["templates"]["add_trusted_device"]
        for key, value in kwargs.items():
            geo_location = f"{geo_location}<li>{key}: {value}</li>"
        body = body.replace("GEO_LOCATION", geo_location)
        subject = Utility.email_conf["email"]["templates"]["add_trusted_device"]
        return body, subject

    @staticmethod
    def __handle_book_a_demo(**kwargs):
        from kairon.shared.plugins.factory import PluginFactory
        from kairon.shared.data.processor import MongoProcessor

        request = kwargs.get("request")
        data = kwargs.get("data")
        MongoProcessor.add_demo_request(**data)
        ip = Utility.get_client_ip(request)
        geo_location = (
            PluginFactory.get_instance(PluginTypes.ip_info.value).execute(ip=ip) or {}
        )
        data.update(geo_location)
        user_details = "Hi,<br>Following demo has been requested for Kairon:<br>"
        body = Utility.email_conf["email"]["templates"]["custom_text_mail"]
        for key, value in data.items():
            user_details = f"{user_details}<li>{key}: {value}</li>"
        subject = Utility.email_conf["email"]["templates"]["book_a_demo_subject"]
        body = body.replace("CUSTOM_TEXT", user_details)
        body = body.replace("SUBJECT", subject)
        return body, subject

    @staticmethod
    def __handle_member_left_bot(**kwargs):
        owner_name = kwargs.get("first_name", "")
        user_name = kwargs.get("user_name", "")
        bot_name = kwargs.get("bot_name", "")
        body = Utility.email_conf["email"]["templates"]["leave_bot_owner_notification"]
        body = body.replace("BOT_OWNER_NAME", owner_name)
        body = body.replace("MEMBER_NAME", user_name)
        body = body.replace("BOT_NAME", bot_name)
        subject = f"Notification: {user_name} has left the {bot_name} bot"
        return body, subject

    def __handle_action_failure(**kwargs):
        bot_name = kwargs.get("bot_name", "NA")
        action_name = kwargs.get("action_name", "NA")
        stack_trace = kwargs.get("stack_trace", "NA")
        user_query_history = kwargs.get("user_query_history", {})
        slot_values = kwargs.get("slot_values", {})
        url = Utility.environment.get("action",{}).get("url")
        body = Utility.email_conf["email"]["templates"]["action_failure"]
        body = body.replace("BOT_NAME", bot_name)
        body = body.replace("ACTION_NAME", action_name)
        body = body.replace("STACK_TRACE", str(stack_trace))
        body = body.replace("USER_QUERY_HISTORY", str(user_query_history))
        body = body.replace("SLOT_VALUES", str(slot_values))
        body = body.replace("ACTION_URL", str(url))
        subject = Utility.email_conf["email"]["templates"]["action_failure_subject"]
        subject = subject.replace("BOT_NAME", bot_name)
        return body, subject
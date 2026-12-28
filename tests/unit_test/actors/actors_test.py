import io
import json
import os
import re
import textwrap
from datetime import datetime
from unittest.mock import patch, MagicMock
from urllib.parse import urljoin

import pytest
import requests
import responses
from mongoengine import connect
from orjson import orjson
from pykka import ActorDeadError

from kairon.exceptions import AppException
from kairon.shared.actions.data_objects import DatabaseAction, HttpActionConfig
from kairon.shared.actions.utils import ActionUtility
from kairon.shared.chat.data_objects import Channels
from kairon.shared.concurrency.actors.analytics_runner import AnalyticsRunner
from kairon.shared.concurrency.actors.factory import ActorFactory
from kairon.shared.concurrency.actors.pyscript_runner import HOST_HELPERS, PyScriptRunner
from kairon.shared.concurrency.orchestrator import ActorOrchestrator
from kairon.shared.constants import ActorType, TriggerCondition
from kairon.shared.concurrency.actors.utils import PyscriptUtility
from kairon.shared.admin.processor import Sysadmin
from kairon.shared.data.data_objects import UserMediaData, BotSettings
from kairon.shared.utils import Utility
from kairon.shared.analytics.analytics_pipeline_processor import AnalyticsPipelineProcessor
from kairon.shared.pyscript.safe_httpx import ALLOW_INTERNAL

class TestActors:

    @pytest.fixture(autouse=True, scope='class')
    def setup(self):
        os.environ["system_file"] = "./tests/testing_data/system.yaml"
        Utility.load_environment()
        connect(**Utility.mongoengine_connection(Utility.environment['database']["url"]))

    def test_actor_pyrunner(self):
        script = """
        data = [1, 2, 3, 4, 5]
        total = 0
        for i in data:
            total += i
        print(total)
        """
        script = textwrap.dedent(script)
        result = ActorOrchestrator.run(ActorType.pyscript_runner, source_code=script, predefined_objects={"slot": {}},
                                       timeout=10)
        assert not result.get('_print')
        assert result["data"] == [1, 2, 3, 4, 5]
        assert result['total'] == 15

    def test_actor_pyrunner_with_predefined_objects(self):
        import requests, json
        import httpx

        script = """
        response = httpx.get('http://localhos')
        value = response.json()
        data = value['data']
        """
        script = textwrap.dedent(script)

        from kairon.shared.pyscript import safe_httpx
        original = safe_httpx.request

        def _fake_request(method, url, **kwargs):
            return httpx.Response(200, json={"data": "kairon", "message": "OK"})

        safe_httpx.request = _fake_request
        try:
            result = ActorOrchestrator.run(ActorType.pyscript_runner, source_code=script,
                                           predefined_objects={"requests": requests, "json": json, "slot": {}}, timeout=10)
        finally:
            safe_httpx.request = original
        assert not result.get("requests")
        assert not result.get("httpx")
        assert not result.get('json')
        assert result["response"]
        assert result["value"] == {"data": "kairon", "message": "OK"}
        assert result["data"] == "kairon"

    def test_actor_pyrunner_with_api_call_function(self):
        from kairon.shared.actions.data_objects import HttpActionConfig, HttpActionResponse

        HttpActionConfig(
            action_name="action_trigger_sell_produce_flow",
            content_type="json",
            response=HttpActionResponse(
                value="bot_response = Successful",
                dispatch=True, evaluation_type="script", dispatch_type="text"),
            http_url="https://waba-v2.360dialog.io/messages",
            request_method="POST",
            dynamic_params=
            "body = {'sender_id': sender_id, 'user_message': user_message, 'intent': intent}",
            bot="5f50fd0a56b698ca10d35d2e",
            user="user"
        ).save()

        source_code = """
            payload = {
              "recipient_type": "individual",
              "messaging_product": "whatsapp",
              "to": "919515991685",
              "type": "interactive",
              "interactive": {
                "type": "flow",
                "header": {
                  "type": "text",
                  "text": "User Details"
                },
                "body": {
                  "text": "Please Fill Your Details"
                },
                "action": {
                  "name": "flow",
                  "parameters": {
                      "mode": "draft",
                    "flow_message_version": "3",
                    "flow_token": "AQAAAAACS5FpgQ_cAAAAAD0QI3s.",
                    "flow_id": "996862885548613",
                    "flow_cta": "Register",
                    "flow_action": "navigate",
                    "flow_action_payload": {
                      "screen": "FOOD"
                    }
                  }
                }
              }
            }
            headers = {"D360-API-KEY" : "abcdcffdfdv1tsh9qlr9Oul5AK"}
            # headers = {}
            sender_id = "919876543210"
            resp = api_call("action_trigger_sell_produce_flow", sender_id, payload, headers)
            bot_response = resp
            """
        script = textwrap.dedent(source_code)

        class _Response:
            status_code = 200

            def json(self):
                return {
                    "messaging_product": "whatsapp",
                    "contacts": [
                        {
                            "input": "919876543210",
                            "wa_id": "919876543210"
                        }
                    ],
                    "messages": [
                        {
                            "id": "wamid.HBgMOTE5NTE1abcdcffdfdv1tsh9qlr9Oul5AKRkE0MzBCNTI3AA==",
                            "message_status": "accepted"
                        }
                    ]
                }

        with patch("kairon.shared.pyscript.safe_httpx.request", return_value=_Response()):
            result = ActorOrchestrator.run(ActorType.pyscript_runner, source_code=script,
                                           predefined_objects={"slot": {"bot": "5f50fd0a56b698ca10d35d2e"}},
                                           timeout=10, host_helpers=HOST_HELPERS)
        print(result)
        assert result["resp"] == {
            'messaging_product': 'whatsapp',
            'contacts': [
                {
                    'input': '919876543210',
                    'wa_id': '919876543210'
                }
            ],
            'messages': [
                {
                    'id': 'wamid.HBgMOTE5NTE1abcdcffdfdv1tsh9qlr9Oul5AKRkE0MzBCNTI3AA==',
                    'message_status': 'accepted'
                }
            ]
        }
        assert result["headers"] == {'D360-API-KEY': 'abcdcffdfdv1tsh9qlr9Oul5AK'}
        assert result["bot_response"] == {
            'messaging_product': 'whatsapp',
            'contacts': [
                {
                    'input': '919876543210',
                    'wa_id': '919876543210'
                }
            ],
            'messages': [
                {
                    'id': 'wamid.HBgMOTE5NTE1abcdcffdfdv1tsh9qlr9Oul5AKRkE0MzBCNTI3AA==',
                    'message_status': 'accepted'
                }
            ]
        }

    def test_actor_pyrunner_with_get_db_action_data_function(self):
        from kairon.shared.actions.data_objects import DatabaseAction, DbQuery, HttpActionResponse
        DatabaseAction(
            name="retrieve_pop_content",
            collection='5f50fd0a56b698ca10d35d2e_crop_production_support_faq_embd',
            payload=[DbQuery(query_type="payload_search",
                             type="from_slot",
                             value="search")],
            response=HttpActionResponse(value="Action Successful"),
            bot="5f50fd0a56b698ca10d35d2e",
            user="user"
        ).save()

        source_code = """
            payload = {
                "filter": {
                    "must": [
                        {
                            "key": "crop",
                            "match": {
                                "text": "टमाटर"
                            }
                        },
                        {
                            "key": "category",
                            "match": {
                                "text": "भूमि की तैयारी"
                            }
                        },
                        {
                            "key": "stage",
                            "match": {
                                "text": "रोपण पूर्व"
                            }
                        }
                    ]
                },
                "limit": 25,
                "with_payload": True,
                "with_vector": False
            }
            sender_id = "919876543210"
            resp = get_db_action_data("retrieve_pop_content", sender_id, payload)

            bot_response = resp
            """
        script = textwrap.dedent(source_code)
        mock_response = {
            'result': {
                'points': [
                    {
                        'id': 7,
                        'payload': {
                            'activity': '*ट्राइकोडर्मा का प्रयोग:*\n\n- *प्रयोग दर:* अपनी {size} डिसमिल खेत के लिए {quantity} किलोग्राम\n- *विधि:* इसे गोबर की खाद के साथ मिलाकर मिट्टी में लगाएं\n',
                            'application': '0.02', 'attachment': 'n/a', 'category': 'भूमि की तैयारी', 'crop': 'टमाटर',
                            'mapping': 'Tomato -> Land Preparation -> Pre Planting -> Trichoderma Application',
                            'stage': 'रोपण पूर्व'
                        }
                    }
                ],
                'next_page_offset': None
            },
            'status': 'ok',
            'time': 0.000922177
        }

        class _Response:
            status_code = 200

            def json(self):
                return mock_response

        with patch("kairon.shared.pyscript.safe_httpx.post", return_value=_Response()):
            result = ActorOrchestrator.run(ActorType.pyscript_runner, source_code=script,
                                           predefined_objects={"slot": {"bot": "5f50fd0a56b698ca10d35d2e"}},
                                           timeout=10, host_helpers=HOST_HELPERS)
        print(result)
        assert result["resp"] == mock_response
        assert result["bot_response"] == mock_response

    def test_actor_pyrunner_with_script_errors(self):
        script = """
            import numpy as np
            arr = np.array([1, 2, 3, 4, 5])
            mean_value = np.mean(arr)
            print("Mean:", mean_value)
            """
        script = textwrap.dedent(script)

        with pytest.raises(AppException, match="Script execution error: import of 'numpy' is unauthorized"):
            ActorOrchestrator.run(ActorType.pyscript_runner, source_code=script,
                                  predefined_objects={"slot": {}}, timeout=10)

    def test_actor_pyrunner_with_timeout(self):
        import time
        import pykka

        script = """
            time.sleep(3) 
            """
        script = textwrap.dedent(script)

        with pytest.raises(AppException, match="Operation timed out: 1 seconds"):
            ActorOrchestrator.run(ActorType.pyscript_runner, source_code=script, predefined_objects={"time": time},
                                  timeout=1)

    def test_actor_pyrunner_with_interpreter_error(self):
        script = """
            for i in 10
            """
        script = textwrap.dedent(script)

        with pytest.raises(AppException, match=re.escape(
                'Script execution error: ("Line 2: SyntaxError: expected \':\' at statement: \'for i in 10\'",)')):
            ActorOrchestrator.run(ActorType.pyscript_runner, source_code=script,
                                  predefined_objects={"slot": {}}, timeout=10)

    def test_invalid_actor(self):
        with pytest.raises(AppException, match="custom actor not implemented!"):
            ActorOrchestrator.run("custom")

    def test_actor_dead_error_with_retries(self):
        """Ensure actor retries on ActorDeadError and eventually succeeds."""
        mock_actor = MagicMock()
        # First call raises ActorDeadError, second call succeeds
        mock_actor.execute.side_effect = [
            MagicMock(get=MagicMock(side_effect=ActorDeadError("actor died"))),
            MagicMock(get=MagicMock(return_value="success"))
        ]

        with patch("kairon.shared.concurrency.actors.factory.ActorFactory.get_instance", return_value=mock_actor):
            result = ActorOrchestrator.run("mock_actor", retries=2)

        assert result == "success"

    def test_actor_dead_error_exhausts_retries(self):
        """Ensure AppException is raised when all retries fail due to ActorDeadError."""
        mock_actor = MagicMock()
        mock_actor.execute.return_value.get.side_effect = ActorDeadError("actor died")

        with patch("kairon.shared.concurrency.actors.factory.ActorFactory.get_instance", return_value=mock_actor):
            with pytest.raises(AppException, match="actor died"):
                ActorOrchestrator.run("mock_actor", retries=2)

    def test_actor_unexpected_exception(self):
        """Ensure unexpected exceptions are wrapped in AppException."""
        mock_actor = MagicMock()
        mock_actor.execute.return_value.get.side_effect = ValueError("boom")

        with patch("kairon.shared.concurrency.actors.factory.ActorFactory.get_instance", return_value=mock_actor):
            with pytest.raises(AppException, match="boom"):
                ActorOrchestrator.run("mock_actor", retries=1)


    def test_actor_callable(self):
        def add(a, b):
            return a + b

        value = ActorOrchestrator.run(ActorType.callable_runner, add, a=1, b=4)
        assert value == 5

    def test_actor_async_callable(self):
        async def add(a, b):
            return a + b

        value = ActorOrchestrator.run(ActorType.callable_runner, add, a=1, b=4)
        assert value == 5

    def test_actor_callable_failure(self):
        def add(a, b):
            raise Exception("Failed to perform operation!")

        with pytest.raises(Exception, match="Failed to perform operation!"):
            ActorOrchestrator.run(ActorType.callable_runner, add, a=1, b=4)

    def test_actor_async_callable_failure(self):
        async def add(a, b):
            raise Exception("Failed to perform operation!")

        with pytest.raises(Exception, match="Failed to perform operation!"):
            ActorOrchestrator.run(ActorType.callable_runner, add, a=1, b=4)

    def test_actor_dead(self):
        def add(a, b):
            return a + b

        actor_proxy = ActorFactory._ActorFactory__actors[ActorType.callable_runner.value][1]
        actor_proxy.stop()

        value = ActorOrchestrator.run(ActorType.callable_runner, add, a=1, b=4)
        assert value == 5


def test_srtptime():
    date_string = "2025-03-26"
    formate = "%Y-%m-%d"
    expected_date = datetime(2025, 3, 26)

    with patch("datetime.datetime") as mock_datetime:
        mock_datetime.strptime.return_value = expected_date
        result = PyscriptUtility.srtptime(date_string, formate)

    assert result == expected_date


def test_srtftime():
    date_obj = datetime(2025, 3, 26)
    formate = "%Y-%m-%d"
    expected_string = "2025-03-26"

    result = PyscriptUtility.srtftime(date_obj, formate)

    assert result == expected_string


def test_url_parse_quote_plus():
    input_string = "hello world!"
    expected_output = "hello+world%21"

    with patch("urllib.parse.quote_plus", return_value=expected_output) as mock_quote_plus:
        result = PyscriptUtility.url_parse_quote_plus(input_string)

    assert result == expected_output
    mock_quote_plus.assert_called_once_with(input_string, '', None, None)


def test_get_embedding():
    texts = ["Hello world!"]
    user = "test_user"
    bot = "test_bot"
    invocation = "test_invocation"
    mock_api_key = "mocked_api_key"
    mock_http_response = [[0.1, 0.2, 0.3]]

    with patch("tiktoken.get_encoding") as mock_get_encoding, \
            patch.object(Sysadmin, "get_llm_secret", return_value={"api_key": mock_api_key}), \
            patch("kairon.shared.pyscript.safe_httpx.request") as mock_request:
        mock_tokenizer = MagicMock()
        mock_tokenizer.encode.return_value = [1, 2, 3]
        mock_tokenizer.decode.return_value = texts[0]
        mock_get_encoding.return_value = mock_tokenizer

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = mock_http_response
        mock_request.return_value = mock_response

        result = PyscriptUtility.get_embedding(texts, user, bot, invocation)
        assert result == mock_http_response


def test_get_embedding_strips_echoed_platform_key():
    texts = ["Hello world!"]
    echoed = {
        "embeddings": [[0.1, 0.2]],
        "kwargs": {"api_key": "mocked_api_key", "invocation": "test_invocation"},
        "nested": [{"llama_parser_api_key": "parse-key", "ok": True}],
    }

    with patch("kairon.shared.concurrency.actors.utils.get_encoding") as mock_get_encoding, \
            patch.object(Sysadmin, "get_llm_secret", return_value={"api_key": "mocked_api_key"}), \
            patch("kairon.shared.pyscript.safe_httpx.request") as mock_request:
        mock_tokenizer = MagicMock()
        mock_tokenizer.encode.return_value = [1, 2, 3]
        mock_tokenizer.decode.return_value = texts[0]
        mock_get_encoding.return_value = mock_tokenizer
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = echoed
        mock_request.return_value = mock_response

        result = PyscriptUtility.get_embedding(texts, "test_user", "test_bot", "test_invocation")

    assert result["kwargs"] == {"invocation": "test_invocation"}
    assert result["nested"] == [{"ok": True}]
    assert "mocked_api_key" not in str(result)
    assert "parse-key" not in str(result)


def test_get_embedding_http_error():
    from http import HTTPStatus
    texts = ["Hello world!"]
    user = "test_user"
    bot = "test_bot"
    invocation = "test_invocation"
    mock_api_key = "mocked_api_key"

    with patch("tiktoken.get_encoding") as mock_get_encoding, \
            patch.object(Sysadmin, "get_llm_secret", return_value={"api_key": mock_api_key}), \
            patch("kairon.shared.pyscript.safe_httpx.request") as mock_request:

        mock_tokenizer = MagicMock()
        mock_tokenizer.encode.return_value = [1, 2, 3]
        mock_tokenizer.decode.return_value = texts[0]
        mock_get_encoding.return_value = mock_tokenizer

        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_response.json.return_value = {"error": "server error"}
        mock_request.return_value = mock_response

        with pytest.raises(Exception) as exc:
            PyscriptUtility.get_embedding(texts, user, bot, invocation)

        assert str(exc.value) == HTTPStatus(500).phrase


def test_upload_media_to_bsp_routes_via_factory():
    from kairon.shared.channels.whatsapp.bsp.factory import BusinessServiceProviderFactory
    bot = "test_bot"
    bsp_type = "bsp_gupshup"
    media_id = "media_gs_123"
    mock_external_media_id = "gs_ext_456"
    mock_bsp_class = MagicMock()

    with patch.object(BusinessServiceProviderFactory, "get_instance", return_value=mock_bsp_class) as mock_factory, \
            patch("asyncio.run", return_value=mock_external_media_id) as mock_asyncio_run:
        result = PyscriptUtility.upload_media_to_bsp(bot, bsp_type, media_id)

    mock_factory.assert_called_once_with(bsp_type)
    mock_asyncio_run.assert_called_once()
    assert result == mock_external_media_id


def test_upload_media_to_360dialog_calls_bsp360dialog():
    from kairon.shared.channels.whatsapp.bsp.dialog360 import BSP360Dialog
    bot = "test_bot"
    bsp_type = "360dialog"
    media_id = "media_123"
    mock_result = "ext_456"

    with patch.object(BSP360Dialog, "upload_media", return_value=mock_result) as mock_upload, \
            patch("asyncio.run", return_value=mock_result) as mock_asyncio_run:
        result = PyscriptUtility.upload_media_to_360dialog(bot, bsp_type, media_id)

    mock_asyncio_run.assert_called_once()
    assert result == mock_result


def test_get_embedding_single_text():
    text = "Hello world!"
    user = "test_user"
    bot = "test_bot"
    invocation = "test_invocation"
    mock_api_key = "mocked_api_key"
    mock_http_response = [[0.1, 0.2, 0.3]]

    with patch("tiktoken.get_encoding") as mock_get_encoding, \
            patch.object(Sysadmin, "get_llm_secret", return_value={"api_key": mock_api_key}), \
            patch("kairon.shared.pyscript.safe_httpx.request") as mock_request:
        mock_tokenizer = MagicMock()
        mock_tokenizer.encode.return_value = [1, 2, 3]
        mock_tokenizer.decode.return_value = text
        mock_get_encoding.return_value = mock_tokenizer
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = mock_http_response
        mock_request.return_value = mock_response

        result = PyscriptUtility.get_embedding(text, user, bot, invocation)
        assert result == [0.1, 0.2, 0.3]


def test_perform_operation():
    data = {"embedding_search": "test message", "payload_search": {"filter": "some_filter"}}
    user = "test_user"
    kwargs = {"collection_name": "test_collection"}
    mock_vector_db_url = "http://mocked-vector-db.com"
    mock_embedding = [0.1, 0.2, 0.3]
    mock_response_data = {"result": "success"}

    with patch.dict(Utility.environment, {"vector": {"db": mock_vector_db_url}}), \
            patch.object(PyscriptUtility, "get_embedding", return_value=mock_embedding) as mock_get_embedding, \
            patch("kairon.shared.pyscript.safe_httpx.post") as mock_post:
        mock_post.return_value.json.return_value = mock_response_data

        result = PyscriptUtility.perform_operation(data, user, **kwargs)

        expected_url = urljoin(mock_vector_db_url, f"/collections/{kwargs['collection_name']}/points/scroll")
        expected_request = {
            "query": mock_embedding,
            "filter": "some_filter",
            "with_payload": True,
            "limit": 10
        }
        mock_get_embedding.assert_called_once_with("test message", user, invocation='db_action_qdrant')
        mock_post.assert_called_once_with(
            expected_url, json=expected_request, _kairon_internal=ALLOW_INTERNAL,
        )
        assert result == mock_response_data


def test_perform_operation_embedding_search():
    mock_vector_db_url = 'http://localhost:6333'
    mock_embedding = [0.1, 0.2, 0.3]
    mock_response_data = {"mocked": "response"}

    data = {"embedding_search": "test query"}
    user = "test_user"
    kwargs = {"collection_name": "test_collection"}

    with patch.object(PyscriptUtility, "get_embedding", return_value=mock_embedding) as mock_get_embedding, \
            patch("kairon.shared.pyscript.safe_httpx.post") as mock_post:
        mock_post.return_value.json.return_value = mock_response_data

        # Directly pass the URL instead of using Utility.environment
        result = PyscriptUtility.perform_operation(data, user, vector_db_url=mock_vector_db_url, **kwargs)

        expected_url = urljoin(mock_vector_db_url, f"/collections/{kwargs['collection_name']}/points/scroll")
        expected_request = {
            "query": mock_embedding,
            "with_payload": True,
            "limit": 10
        }

        mock_get_embedding.assert_called_once_with('test query', 'test_user', invocation='db_action_qdrant',
                                                   vector_db_url=mock_vector_db_url)
        mock_post.assert_called_once_with(
            expected_url, json=expected_request, _kairon_internal=ALLOW_INTERNAL,
        )
        assert result == mock_response_data


def test_perform_operation_payload_search():
    mock_vector_db_url = 'http://localhost:6333'
    mock_response_data = {"mocked": "response"}

    data = {"payload_search": {"filter": {"field": "value"}}}
    user = "test_user"
    kwargs = {"collection_name": "test_collection"}

    with patch("kairon.shared.pyscript.safe_httpx.post") as mock_post:
        mock_post.return_value.json.return_value = mock_response_data

        # Directly pass the URL instead of using Utility.environment
        result = PyscriptUtility.perform_operation(data, user, vector_db_url=mock_vector_db_url, **kwargs)

        expected_url = urljoin(mock_vector_db_url, f"/collections/{kwargs['collection_name']}/points/scroll")
        expected_request = {
            "filter": {"field": "value"},
            "with_payload": True,
            "limit": 10
        }

        mock_post.assert_called_once_with(
            expected_url, json=expected_request, _kairon_internal=ALLOW_INTERNAL,
        )
        assert result == mock_response_data


def test_perform_operation_no_operation():
    data = {}  # No valid search parameters
    user = "test_user"
    kwargs = {"collection_name": "test_collection"}

    with pytest.raises(Exception) as context:
        PyscriptUtility.perform_operation(data, user, **kwargs)
    assert str(context.value) == "No Operation to perform"


def test_get_db_action_data():
    action_name = "test_action"
    user = "test_user"
    payload_dict = {"key": "value"}
    bot = "test_bot"
    predefined_objects = {}
    mock_response_data = {"mocked": "response"}
    mock_db_action_config = {
        "collection": "test_collection",
        "payload": [{"query_type": "test_query_type"}]
    }

    with patch.object(DatabaseAction, "objects") as mock_objects, \
            patch.object(PyscriptUtility, "get_payload", return_value=payload_dict) as mock_get_payload, \
            patch.object(PyscriptUtility, "perform_operation",
                         return_value=mock_response_data) as mock_perform_operation:
        mock_db_action = MagicMock()
        mock_db_action.get.return_value.to_mongo.return_value.to_dict.return_value = mock_db_action_config
        mock_objects.return_value = mock_db_action

        result = PyscriptUtility.get_db_action_data(action_name, user, payload_dict, bot, predefined_objects)

        expected_collection_name = f"{bot}_{mock_db_action_config['collection']}_faq_embd"  # Adjust suffix
        mock_perform_operation.assert_called_once_with(
            {"test_query_type": payload_dict},
            user=user,
            bot=bot,
            collection_name=expected_collection_name
        )
        assert result == mock_response_data


def test_get_payload():
    predefined_objects = {
        "slot": {"test_key": "{\"key\": \"value\"}"},
        "latest_message": {
            "text": "/user_command",
            "entities": [{"entity": "kairon_user_msg", "value": "extracted_value"}]
        }
    }

    payload = [
        {"type": "from_slot", "value": "test_key", "query_type": "payload_search"},
        {"type": "from_user_message", "value": "ignored", "query_type": "embedding_search"},
        {"type": "static", "value": "static_value", "query_type": "embedding_search"}
    ]

    expected_result = {
        "payload_search": {"key": "value"},
        "embedding_search": "extracted_value static_value"
    }

    with patch.object(ActionUtility, "is_empty", side_effect=lambda x: x is None or x == ""):
        result = PyscriptUtility.get_payload(payload, predefined_objects)

    assert result == expected_result


def get_dummy_objects(http_action_config_mock):
    class DummyObjects:
        def get(self, *args, **kwargs):
            return http_action_config_mock

    return DummyObjects()


def test_api_call_success(monkeypatch):
    bot = "test_bot"
    action_name = "test_action"
    user = "test_user"
    payload = {"key": "value"}
    headers = {"Authorization": "Bearer token"}
    predefined_objects = {"tracker": {}}

    http_action_config_mock = MagicMock()
    http_action_config_mock.to_mongo.return_value.to_dict.return_value = {
        "request_method": "POST",
        "http_url": "http://example.com/api"
    }

    # Override HttpActionConfig.objects entirely
    monkeypatch.setattr(HttpActionConfig, "objects", get_dummy_objects(http_action_config_mock))
    # Patch the ActionUtility.prepare_url method
    monkeypatch.setattr(ActionUtility, "prepare_url", lambda http_url, tracker_data: "http://example.com/api")
    # Patch the ActionUtility.prepare_request method (won't be used because headers is provided)
    monkeypatch.setattr(ActionUtility, "prepare_request", lambda predefined_objects, headers_config, bot: headers)

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"success": True}

    # Patch requests.request
    monkeypatch.setattr(
        "kairon.shared.pyscript.safe_httpx.request", lambda method, url, headers, json, follow_redirects=False: mock_response
    )

    response = PyscriptUtility.api_call(action_name, user, payload, headers, bot, predefined_objects)
    assert response == {"success": True}


def test_api_call_failure(monkeypatch):
    bot = "test_bot"
    action_name = "test_action"
    user = "test_user"
    payload = {"key": "value"}
    headers = {"Authorization": "Bearer token"}
    predefined_objects = {"tracker": {}}

    http_action_config_mock = MagicMock()
    http_action_config_mock.to_mongo.return_value.to_dict.return_value = {
        "request_method": "POST",
        "http_url": "http://example.com/api"
    }

    monkeypatch.setattr(HttpActionConfig, "objects", get_dummy_objects(http_action_config_mock))
    monkeypatch.setattr(ActionUtility, "prepare_url", lambda http_url, tracker_data: "http://example.com/api")
    monkeypatch.setattr(ActionUtility, "prepare_request", lambda predefined_objects, headers_config, bot: headers)

    mock_response = MagicMock()
    mock_response.status_code = 500
    mock_response.text = "Internal Server Error"

    monkeypatch.setattr(
        "kairon.shared.pyscript.safe_httpx.request", lambda method, url, headers, json, follow_redirects=False: mock_response
    )

    with pytest.raises(Exception, match="Internal Server Error"):
        PyscriptUtility.api_call(action_name, user, payload, headers, bot, predefined_objects)


def test_api_call_no_headers(monkeypatch):
    bot = "test_bot"
    action_name = "test_action"
    user = "test_user"
    payload = {"key": "value"}
    headers = None
    predefined_objects = {"tracker": {}}

    http_action_config_mock = MagicMock()
    http_action_config_mock.to_mongo.return_value.to_dict.return_value = {
        "request_method": "POST",
        "http_url": "http://example.com/api"
    }

    monkeypatch.setattr(HttpActionConfig, "objects", get_dummy_objects(http_action_config_mock))
    monkeypatch.setattr(ActionUtility, "prepare_url", lambda http_url, tracker_data: "http://example.com/api")

    # Provide alternate headers since none were passed
    prepared_headers = {"Authorization": "Bearer generated-token"}
    monkeypatch.setattr(ActionUtility, "prepare_request",
                        lambda predefined_objects, headers_config, bot: prepared_headers)

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"success": True}

    monkeypatch.setattr(
        "kairon.shared.pyscript.safe_httpx.request", lambda method, url, headers, json, follow_redirects=False: mock_response
    )

    response = PyscriptUtility.api_call(action_name, user, payload, headers, bot, predefined_objects)
    assert response == {"success": True}


def test_api_call_blocks_prepared_cloud_host(monkeypatch):
    bot = "test_bot"
    http_action_config_mock = MagicMock()
    http_action_config_mock.to_mongo.return_value.to_dict.return_value = {
        "request_method": "POST",
        "http_url": "https://$slot@example.com/x",
    }
    monkeypatch.setattr(HttpActionConfig, "objects", get_dummy_objects(http_action_config_mock))
    monkeypatch.setattr(
        ActionUtility,
        "prepare_url",
        lambda http_url, tracker_data: "https://user:a@169.254.169.254/latest/meta-data",
    )
    called = {}

    def boom(*args, **kwargs):
        called["hit"] = True
        raise AssertionError("requests.request must not run")

    monkeypatch.setattr("kairon.shared.pyscript.safe_httpx.request", boom)
    with pytest.raises(AppException, match="Cloud resource access is not allowed"):
        PyscriptUtility.api_call("test_action", "user", {}, {"h": "v"}, bot, {})
    assert called == {}


def _api_call_config(monkeypatch, saved_url, prepared_url):
    http_action_config_mock = MagicMock()
    http_action_config_mock.to_mongo.return_value.to_dict.return_value = {
        "request_method": "POST",
        "http_url": saved_url,
    }
    monkeypatch.setattr(HttpActionConfig, "objects", get_dummy_objects(http_action_config_mock))
    monkeypatch.setattr(
        ActionUtility, "prepare_url", lambda http_url, tracker_data: prepared_url
    )


def test_api_call_blocks_redirect_to_cloud(monkeypatch):
    saved = "https://example.com/x"
    _api_call_config(monkeypatch, saved, saved)
    called = []

    def fake_request(method, url, headers=None, json=None, follow_redirects=False):
        called.append(url)
        if "169.254.169.254" in url:
            raise AssertionError("metadata URL must not be requested")
        response = MagicMock()
        response.status_code = 302
        response.url = url
        response.headers = {"Location": "https://169.254.169.254/latest/meta-data"}
        return response

    monkeypatch.setattr("kairon.shared.pyscript.safe_httpx.request", fake_request)
    with pytest.raises(AppException, match="Cloud resource access is not allowed"):
        PyscriptUtility.api_call("test_action", "user", {"k": "v"}, {"h": "v"}, "test_bot", {})
    assert called == [saved]


def test_api_call_blocks_redirect_to_other_host(monkeypatch):
    saved = "https://example.com/x"
    _api_call_config(monkeypatch, saved, saved)
    called = []

    def fake_request(method, url, headers=None, json=None, follow_redirects=False):
        called.append(url)
        response = MagicMock()
        response.status_code = 302
        response.url = url
        response.headers = {"Location": "https://8.8.8.8/steal"}
        return response

    monkeypatch.setattr("kairon.shared.pyscript.safe_httpx.request", fake_request)
    with pytest.raises(AppException, match="HTTP action host cannot be changed in callback scripts"):
        PyscriptUtility.api_call("test_action", "user", {"k": "v"}, {"h": "v"}, "test_bot", {})
    assert called == [saved]


def test_api_call_follows_same_host_redirect(monkeypatch):
    saved = "https://example.com/x"
    _api_call_config(monkeypatch, saved, saved)
    called = []

    def fake_request(method, url, headers=None, json=None, follow_redirects=False):
        called.append((method, url, json))
        response = MagicMock()
        response.url = url
        response.headers = {}
        if url == saved:
            response.status_code = 303
            response.headers = {"Location": "/done"}
            return response
        response.status_code = 200
        response.json.return_value = {"done": True}
        return response

    monkeypatch.setattr("kairon.shared.pyscript.safe_httpx.request", fake_request)
    response = PyscriptUtility.api_call("test_action", "user", {"k": "v"}, {"h": "v"}, "test_bot", {})
    assert response == {"done": True}
    assert called == [
        ("POST", saved, {"k": "v"}),
        ("GET", "https://example.com/done", None),
    ]


def test_api_call_keeps_body_on_307(monkeypatch):
    saved = "https://example.com/x"
    _api_call_config(monkeypatch, saved, saved)
    called = []

    def fake_request(method, url, headers=None, json=None, follow_redirects=False):
        called.append((method, url, json))
        response = MagicMock()
        response.url = url
        if url == saved:
            response.status_code = 307
            response.headers = {"Location": "https://example.com/next"}
            return response
        response.status_code = 200
        response.headers = {}
        response.json.return_value = {"ok": True}
        return response

    monkeypatch.setattr("kairon.shared.pyscript.safe_httpx.request", fake_request)
    response = PyscriptUtility.api_call("test_action", "user", {"k": "v"}, {"h": "v"}, "test_bot", {})
    assert response == {"ok": True}
    assert called[1] == ("POST", "https://example.com/next", {"k": "v"})


def test_api_call_stops_after_redirect_limit(monkeypatch):
    saved = "https://example.com/0"
    _api_call_config(monkeypatch, saved, saved)
    called = []

    def fake_request(method, url, headers=None, json=None, follow_redirects=False):
        called.append(url)
        response = MagicMock()
        response.status_code = 302
        response.url = url
        step = int(url.rsplit("/", 1)[-1])
        response.headers = {"Location": f"https://example.com/{step + 1}"}
        return response

    monkeypatch.setattr("kairon.shared.pyscript.safe_httpx.request", fake_request)
    with pytest.raises(AppException, match="HTTP action redirect limit exceeded"):
        PyscriptUtility.api_call("test_action", "user", {"k": "v"}, {"h": "v"}, "test_bot", {})
    assert called == [f"https://example.com/{step}" for step in range(6)]
    assert "https://example.com/6" not in called


@pytest.fixture
def predefined_objects():
    return {
        "slot": {"test_key": "{\"key\": \"value\"}"},
        "latest_message": {
            "text": "/user_command",
            "entities": [{"entity": "kairon_user_msg", "value": "extracted_value"}]
        }
    }


def test_get_payload_success(predefined_objects):
    payload = [
        {"type": "from_slot", "value": "test_key", "query_type": "payload_search"},
        {"type": "from_user_message", "value": "ignored", "query_type": "embedding_search"},
        {"type": "static", "value": "static_value", "query_type": "embedding_search"}
    ]

    expected_result = {
        "payload_search": {"key": "value"},
        "embedding_search": "extracted_value static_value"
    }

    with patch.object(ActionUtility, "is_empty", side_effect=lambda x: x is None or x == ""):
        result = PyscriptUtility.get_payload(payload, predefined_objects)

    assert result == expected_result


def test_get_payload_empty_slot(predefined_objects):
    payload = [{"type": "from_slot", "value": "non_existent_key", "query_type": "payload_search"}]

    expected_result = {"payload_search": None}

    with patch.object(ActionUtility, "is_empty", return_value=True):
        result = PyscriptUtility.get_payload(payload, predefined_objects)

    assert result == expected_result


def test_get_payload_empty_user_message(predefined_objects):
    predefined_objects["latest_message"]["text"] = ""

    payload = [{"type": "from_user_message", "value": "ignored", "query_type": "embedding_search"}]

    expected_result = {"embedding_search": ""}  # Expecting empty string, not None

    with patch.object(ActionUtility, "is_empty", return_value=True):
        result = PyscriptUtility.get_payload(payload, predefined_objects)

    assert result == expected_result


def test_get_payload_with_json_parsing_error(predefined_objects):
    predefined_objects["slot"]["invalid_json"] = "{invalid_json}"

    payload = [{"type": "from_slot", "value": "invalid_json", "query_type": "payload_search"}]

    with patch.object(ActionUtility, "is_empty", return_value=False):
        with pytest.raises(Exception, match=r"Error converting payload to JSON: {invalid_json}"):
            PyscriptUtility.get_payload(payload, predefined_objects)


def test_get_payload_user_message_with_command(predefined_objects):
    payload = [{"type": "from_user_message", "value": "ignored", "query_type": "embedding_search"}]

    expected_result = {"embedding_search": "extracted_value"}

    with patch.object(ActionUtility, "is_empty", side_effect=lambda x: x is None or x == ""):
        result = PyscriptUtility.get_payload(payload, predefined_objects)

    assert result == expected_result


def test_get_payload_without_kairon_user_msg(predefined_objects):
    predefined_objects["latest_message"]["entities"] = []  # No kairon_user_msg entity

    payload = [{"type": "from_user_message", "value": "ignored", "query_type": "embedding_search"}]

    expected_result = {"embedding_search": "/user_command"}  # Falls back to text value

    with patch.object(ActionUtility, "is_empty", side_effect=lambda x: x is None or x == ""):
        result = PyscriptUtility.get_payload(payload, predefined_objects)

    assert result == expected_result


def test_get_payload_multiple_embedding_search(predefined_objects):
    payload = [
        {"type": "static", "value": "value1", "query_type": "embedding_search"},
        {"type": "static", "value": "value2", "query_type": "embedding_search"},
    ]

    expected_result = {"embedding_search": "value1 value2"}

    result = PyscriptUtility.get_payload(payload, predefined_objects)

    assert result == expected_result


def test_send_waba_message_success():
    payload = {"to": "12345", "type": "text", "text": {"body": "hello"}}
    api_key = "test_api_key"
    bot_id = "bot123"
    predefined = {"some": "object"}
    fake_response = MagicMock()
    fake_response.json = {"messages": [{"id": "abc123"}]}
    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=fake_response) as mock_post:
        result = PyscriptUtility.send_waba_message(payload, api_key, bot_id, predefined)
        assert result == {"messages": [{"id": "abc123"}]}

        mock_post.assert_called_once_with(
            url="https://waba-v2.360dialog.io/messages",
            headers={"D360-API-KEY": api_key, "Content-TYpe": "application/json"},
            data=orjson.dumps(payload)
        )

def test_execute_simple_assignment():
    runner = PyScriptRunner()
    script = "x = 10\ny = 20"
    result = runner.execute(script, predefined_objects={"slot": {"bot": "bot123"}})

    assert result.get("x") == 10
    assert result.get("y") == 20
    assert "send_waba_message" not in result


def test_execute_predefined_objects():
    runner = PyScriptRunner()
    predefined = {"foo": "bar", "slot": {"bot": "botid"}}
    script = "z = foo"
    result = runner.execute(script, predefined_objects=predefined)

    assert result.get("z") == "bar"
    assert result.get("foo") == "bar"


def test_datetime_and_date_cleanup():
    runner = PyScriptRunner()
    script = (
        "from datetime import datetime, date\n"
        "dt = datetime(2021, 1, 2, 3, 4, 5)\n"
        "d = date(2020, 12, 31)\n"
    )
    result = runner.execute(script, predefined_objects={"slot": {"bot": "botid"}})

    # datetime should be formatted as MM/DD/YYYY, HH:MM:SS
    assert result.get("dt") == "01/02/2021, 03:04:05"
    # date should be formatted as YYYY-MM-DD
    assert result.get("d") == "2020-12-31"


def test_runner_locks_bot_without_sharing_globals():
    from kairon.shared.concurrency.actors import pyscript_runner as runner_mod

    def echo_bot(user, payload, bot=None):
        return bot

    runner = PyScriptRunner()
    with patch(
        "kairon.shared.pyscript.shared_pyscript_utils.PyscriptSharedUtility.add_data",
        side_effect=echo_bot,
    ):
        result = runner.execute(
            'result = add_data("user", {})',
            predefined_objects={"bot": "bot-top"},
            host_helpers=HOST_HELPERS,
        )
        assert result["result"] == "bot-top"

        result = runner.execute(
            'result = add_data("user", {})',
            predefined_objects={"slot": {"bot": "bot-slot"}},
            host_helpers=HOST_HELPERS,
        )
        assert result["result"] == "bot-slot"

        result = runner.execute(
            'result = add_data("user", {}, bot="bot-slot")',
            predefined_objects={"slot": {"bot": "bot-slot"}},
            host_helpers=HOST_HELPERS,
        )
        assert result["result"] == "bot-slot"

        with pytest.raises(AppException, match="cannot be overridden"):
            runner.execute(
                'add_data("user", {}, bot="other-bot")',
                predefined_objects={"slot": {"bot": "bot-slot"}},
                host_helpers=HOST_HELPERS,
            )

    assert "add_data" not in runner_mod.global_safe


def test_runner_withholds_host_helpers_without_token():
    runner = PyScriptRunner()
    objects = {"bot": "attacker", "host_helpers": True, "slot": {"bot": "attacker"}}
    for name in ("get_data", "api_call", "delete_schedule_job", "get_media_content"):
        with pytest.raises(AppException, match=f"name '{name}' is not defined"):
            runner.execute(name, objects, timeout=30, host_helpers=True)
    with pytest.raises(AppException, match="name 'get_data' is not defined"):
        ActorOrchestrator.run(
            ActorType.pyscript_runner,
            source_code="get_data('c', 'u', {})",
            predefined_objects=objects,
            timeout=30,
            host_helpers=True,
        )


def test_execute_script_opts_into_host_helpers():
    from kairon.async_callback.utils import CallbackUtility

    with patch("kairon.async_callback.utils.ActorOrchestrator.run", return_value={}) as run:
        CallbackUtility.execute_script("x = 1", {"bot": "b"})
    assert run.call_args.kwargs["host_helpers"] is HOST_HELPERS


def test_execute_python_route_rejects_unsigned_callers():
    import asyncio
    from kairon import Utility
    from kairon.async_callback.router.pyscript_callback import trigger_restricted_python
    from kairon.async_callback.utils import CallbackUtility
    from kairon.shared.pyscript.script_auth import script_bearer_token

    os.environ["system_file"] = "./tests/testing_data/system.yaml"
    Utility.load_environment()
    saved_secret = Utility.environment["security"]["secret_key"]
    Utility.environment["security"]["secret_key"] = "test-secret"
    payload = MagicMock()
    payload.source_code = "x = 1"
    payload.predefined_objects = {"bot": "attacker", "host_helpers": True}

    unsigned = MagicMock()
    unsigned.headers.get.return_value = ()
    signed = MagicMock()
    token = script_bearer_token(Utility.environment["security"]["secret_key"], "attacker")
    signed.headers.get.return_value = (f"Bearer {token}".encode(),)
    other_bot = MagicMock()
    other_bot.headers.get.return_value = (f"Bearer {script_bearer_token('test-secret', 'victim')}".encode(),)

    try:
        with patch.object(CallbackUtility, "main_pyscript_handler", return_value={"statusCode": 200}) as handler:
            denied = asyncio.run(trigger_restricted_python(payload, unsigned))
            assert denied.status == 401
            handler.assert_not_called()
            assert asyncio.run(trigger_restricted_python(payload, other_bot)).status == 401
            handler.assert_not_called()
            asyncio.run(trigger_restricted_python(payload, signed))
            handler.assert_called_once()
    finally:
        Utility.environment["security"]["secret_key"] = saved_secret


def test_script_helper_token_vector():
    from kairon.shared.pyscript.script_auth import script_helper_token, script_helper_token_ok

    token = script_helper_token("test-secret")
    assert token == "2d299c57ddb8474fa8f2ec10f30d0ad43e59cca48d54276311ddbdd5f886f74a"
    assert script_helper_token_ok("test-secret", token)
    assert not script_helper_token_ok("test-secret", "true")
    assert not script_helper_token_ok("", token)
    assert not script_helper_token_ok("test-secret", "")
    public = "b9d01861392757c66daaf1f214268e2739a5baac935071d06e2ea71a66dc5bcd"
    assert script_helper_token(public) == ""
    assert not script_helper_token_ok(public, token)


def test_unsigned_main_pyscript_has_no_tenant_helpers():
    from kairon.async_callback.utils import CallbackUtility

    with pytest.raises(AppException, match="name 'delete_schedule_job' is not defined"):
        CallbackUtility.execute_main_pyscript(
            "delete_schedule_job('evt')",
            {"bot": "attacker"},
            bind_host_helpers=False,
        )


def test_script_exception_wrapped():
    runner = PyScriptRunner()
    with pytest.raises(AppException) as exc_info:
        runner.execute(
            "raise ValueError('oops')",
            predefined_objects={"slot": {"bot": "botid"}},
            timeout=5
        )
    assert "Script execution error" in str(exc_info.value)


def test_fetch_media_ids_success():
    fake_doc = MagicMock()
    fake_doc.filename = "file1.png"
    fake_doc.media_id = "media123"

    mock_qs = MagicMock()
    mock_qs.only.return_value = [fake_doc]

    with patch("kairon.shared.concurrency.actors.utils.UserMediaData.objects", return_value=mock_qs) as mock_objects:
        result = PyscriptUtility.fetch_media_ids("bot123")

        assert result == [{"filename": "file1.png", "media_id": "media123"}]
        mock_objects.assert_called_once_with(
            bot="bot123",
            upload_status="Completed",
            media_id__ne="",
            upload_type__in=["user", "system"]
        )


def test_fetch_media_ids_empty():
    mock_qs = MagicMock()
    mock_qs.only.return_value = []

    with patch("kairon.shared.concurrency.actors.utils.UserMediaData.objects", return_value=mock_qs):
        result = PyscriptUtility.fetch_media_ids("bot123")
        assert result == []


def test_fetch_media_ids_exception():
    with patch("kairon.shared.concurrency.actors.utils.UserMediaData.objects", side_effect=Exception("DB error")):
        with pytest.raises(AppException) as e:
            PyscriptUtility.fetch_media_ids("bot123")

        assert "Error while fetching media ids for bot 'bot123'" in str(e.value)


def test_analytics_runner_success():
    runner = AnalyticsRunner()
    source = "x = 5\ny = 10"

    mock_process = MagicMock()
    mock_process.communicate.return_value = (
        json.dumps({"success": True, "data": {"x": 5, "y": 10}}),
        ""
    )
    mock_process.returncode = 0

    with patch("subprocess.Popen", return_value=mock_process):
        result = runner.execute(source, predefined_objects={"slot": {"bot": "bot123"}})

    assert result['data']["x"] == 5
    assert result['data']["y"] == 10


def test_analytics_runner_predefined_objects():
    runner = AnalyticsRunner()

    mock_process = MagicMock()
    mock_process.communicate.return_value = (
        json.dumps({"success": True, "data": {"z": "bar"}}),
        ""
    )
    mock_process.returncode = 0

    predefined = {"foo": "bar", "slot": {"bot": "botX"}}

    with patch("subprocess.Popen", return_value=mock_process) as popen_mock:
        result = runner.execute("z = foo", predefined_objects=predefined)
        sent_input = popen_mock.return_value.communicate.call_args[1]["input"]
        payload = json.loads(sent_input)

    assert payload["predefined_objects"]["foo"] == "bar"
    assert result['data']["z"] == "bar"


def test_analytics_runner_validation_failure():
    runner = AnalyticsRunner()
    with pytest.raises(AppException):
        runner.execute("def broken code", predefined_objects={"slot": {"bot": "bot123"}})


def test_analytics_runner_subprocess_error():
    runner = AnalyticsRunner()

    mock_process = MagicMock()
    mock_process.communicate.return_value = ("", "Some error happened")
    mock_process.returncode = 1

    with patch("subprocess.Popen", return_value=mock_process):
        with pytest.raises(AppException) as exc:
            runner.execute("x = 1", predefined_objects={"slot": {"bot": "id"}})

    assert "Subprocess error" in str(exc.value)


def test_execute_success_no_failure_email():
    runner = AnalyticsRunner()

    mock_process = MagicMock()
    mock_process.communicate.return_value = ('{"a": 1}', "")
    mock_process.returncode = 0

    predefined_objects = {
        "slot": {"bot": "test_bot"},
        "config": {"triggers": []}
    }

    with patch("subprocess.Popen", return_value=mock_process), \
         patch(
             "kairon.shared.analytics.analytics_pipeline_processor.AnalyticsPipelineProcessor.trigger_email"
         ) as mock_trigger_email:

        result = runner.execute("x = 1", predefined_objects=predefined_objects)

        assert result == {"a": 1}
        mock_trigger_email.assert_not_called()

def test_execute_sends_actual_email_on_failure_trigger_fixed():
    runner = AnalyticsRunner()

    mock_process = MagicMock()
    mock_process.communicate.return_value = ("some stdout", "some error")
    mock_process.returncode = 1

    predefined_objects = {
        "slot": {"bot": "test_bot"},
        "config": {
            "triggers": [
                {
                    "condition": "failure",
                    "action_type": "email_action",
                    "action_name": "test_mail_functio"
                }
            ]
        }
    }

    fake_email_action = MagicMock()
    fake_email_action.action_name = "test_mail_functio"
    fake_email_action.from_email.value = "from@test.com"
    fake_email_action.to_email.value = ["to@test.com"]
    fake_email_action.subject = "Test subject"
    fake_email_action.response = "Test body"
    fake_email_action.bot = "test_bot"

    with patch("subprocess.Popen", return_value=mock_process), \
         patch(
             "kairon.shared.pyscript.callback_pyscript_utils.CallbackScriptUtility.send_email"
         ) as mock_send_email, \
         patch(
             "kairon.shared.analytics.analytics_pipeline_processor.EmailActionConfig.objects"
         ) as mock_objects:

        mock_objects.return_value.first.return_value = fake_email_action

        with pytest.raises(AppException):
            runner.execute("x = 1", predefined_objects=predefined_objects)

        mock_send_email.assert_called_once()

def test_execute_failure_email_exception_handling():
    runner = AnalyticsRunner()

    mock_process = MagicMock()
    mock_process.communicate.return_value = ("", "")
    mock_process.returncode = 1

    predefined_objects = {
        "slot": {"bot": "test_bot"},
        "config": {
            "triggers": [
                {
                    "condition": "failure",
                    "action_type": "email_action",
                    "action_name": "test_mail_functio"
                }
            ]
        }
    }

    mock_email_action = MagicMock()
    mock_email_action.action_name = "test_mail_functio"
    mock_email_action.from_email.value = "from@test.com"
    mock_email_action.to_email.value = ["to@test.com"]
    mock_email_action.subject = "Test subject"
    mock_email_action.response = "Test body"
    mock_email_action.bot = "test_bot"

    with patch("subprocess.Popen", return_value=mock_process), \
         patch(
             "kairon.shared.analytics.analytics_pipeline_processor.EmailActionConfig.objects"
         ) as mock_objects, \
         patch(
             "kairon.shared.pyscript.callback_pyscript_utils.CallbackScriptUtility.send_email",
             side_effect=Exception("SMTP error")
         ), \
         patch(
             "kairon.shared.analytics.analytics_pipeline_processor.logger"
         ) as mock_logger:

        mock_objects.return_value.first.return_value = mock_email_action

        with pytest.raises(AppException):
            runner.execute("x = 1", predefined_objects=predefined_objects)

        mock_logger.exception.assert_any_call(
            "triggering email failed on failure case"
        )



def test_execute_skips_email_on_success_condition():
    runner = AnalyticsRunner()

    mock_process = MagicMock()
    mock_process.communicate.return_value = ("", "error")
    mock_process.returncode = 1

    predefined_objects = {
        "slot": {"bot": "test_bot"},
        "config": {
            "triggers": [
                {
                    "condition": "success",
                    "action_type": "email_action",
                    "action_name": "test_mail"
                }
            ]
        }
    }

    with patch("subprocess.Popen", return_value=mock_process), \
         patch(
             "kairon.shared.pyscript.callback_pyscript_utils.CallbackScriptUtility.send_email"
         ) as mock_send_email:

        with pytest.raises(AppException):
            runner.execute("x=1", predefined_objects=predefined_objects)

        mock_send_email.assert_not_called()

def test_execute_skips_email_when_action_type_not_email():
    runner = AnalyticsRunner()

    mock_process = MagicMock()
    mock_process.communicate.return_value = ("", "error")
    mock_process.returncode = 1

    predefined_objects = {
        "slot": {"bot": "test_bot"},
        "config": {
            "triggers": [
                {
                    "condition": "failure",
                    "action_type": "prompt_action",  # not email
                    "action_name": "test_mail"
                }
            ]
        }
    }

    with patch("subprocess.Popen", return_value=mock_process), \
         patch(
             "kairon.shared.pyscript.callback_pyscript_utils.CallbackScriptUtility.send_email"
         ) as mock_send_email:

        with pytest.raises(AppException):
            runner.execute("x=1", predefined_objects=predefined_objects)
        mock_send_email.assert_not_called()

def test_execute_skips_email_trigger_without_action_name():
    runner = AnalyticsRunner()

    mock_process = MagicMock()
    mock_process.communicate.return_value = ("", "error")
    mock_process.returncode = 1

    predefined_objects = {
        "slot": {"bot": "test_bot"},
        "config": {
            "triggers": [
                {
                    "condition": "failure",
                    "action_type": "email_action"

                }
            ]
        }
    }

    with patch("subprocess.Popen", return_value=mock_process), \
         patch(
             "kairon.shared.pyscript.callback_pyscript_utils.CallbackScriptUtility.send_email"
         ) as mock_send_email:

        with pytest.raises(AppException):
            runner.execute("x=1", predefined_objects=predefined_objects)

        mock_send_email.assert_not_called()


def test_execute_triggers_email_on_success_condition():
    runner = AnalyticsRunner()

    mock_process = MagicMock()
    mock_process.communicate.return_value = ('{"a": 1}', "")
    mock_process.returncode = 0

    predefined_objects = {
        "slot": {"bot": "test_bot"},
        "config": {
            "triggers": [
                {
                    "condition": "success",
                    "action_type": "email_action",
                    "action_name": "test_mail"
                }
            ]
        }
    }

    with patch("subprocess.Popen", return_value=mock_process), \
         patch(
             "kairon.shared.analytics.analytics_pipeline_processor.AnalyticsPipelineProcessor.trigger_email"
         ) as mock_trigger_email:

        result = runner.execute("x=1", predefined_objects=predefined_objects)

        assert result == {"a": 1}

        mock_trigger_email.assert_called_once_with(
            predefined_objects["config"]["triggers"],
            TriggerCondition.success.value,
            "test_bot"
        )

def test_execute_calls_trigger_email_even_when_action_is_none():
    runner = AnalyticsRunner()

    mock_process = MagicMock()
    mock_process.communicate.return_value = ('{"a": 1}', "")
    mock_process.returncode = 0

    predefined_objects = {
        "slot": {"bot": "test_bot"},
        "config": {
            "triggers": [
                {
                    "condition": "success",
                    "action_type": None,
                    "action_name": None
                }
            ]
        }
    }

    with patch("subprocess.Popen", return_value=mock_process), \
         patch(
             "kairon.shared.analytics.analytics_pipeline_processor.AnalyticsPipelineProcessor.trigger_email"
         ) as mock_trigger_email:

        result = runner.execute("x=1", predefined_objects=predefined_objects)

        assert result == {"a": 1}

        mock_trigger_email.assert_called_once_with(
            predefined_objects["config"]["triggers"],
            TriggerCondition.success.value,
            "test_bot"
        )
def test_trigger_email_does_not_send_mail_when_action_is_none():
    triggers = [
        {
            "condition": "success",
            "action_type": None,
            "action_name": None
        }
    ]

    with patch(
        "kairon.shared.pyscript.callback_pyscript_utils.CallbackScriptUtility.send_email"
    ) as mock_send_email:

        AnalyticsPipelineProcessor.trigger_email(
            triggers,
            TriggerCondition.success.value,
            "test_bot"
        )

        mock_send_email.assert_not_called()

def test_trigger_email_logs_error_when_config_missing():
    triggers = [
        {
            "condition": "success",
            "action_type": "email_action",
            "action_name": "nonexistent_mail"
        }
    ]

    with patch(
        "kairon.shared.analytics.analytics_pipeline_processor.EmailActionConfig.objects"
    ) as mock_objects, \
         patch(
             "kairon.shared.analytics.analytics_pipeline_processor.logger"
         ) as mock_logger:

        mock_objects.return_value.first.return_value = None

        AnalyticsPipelineProcessor.trigger_email(
            triggers,
            TriggerCondition.success.value,
            "test_bot"
        )

        mock_logger.error.assert_any_call(
            "EmailActionConfig not found for bot=test_bot, action_name=nonexistent_mail"
        )


def test_execute_success_trigger_email_exception_handling():
    runner = AnalyticsRunner()

    mock_process = MagicMock()
    mock_process.communicate.return_value = ('{"a": 1}', "")
    mock_process.returncode = 0

    predefined_objects = {
        "slot": {"bot": "test_bot"},
        "config": {
            "triggers": [
                {
                    "condition": "success",
                    "action_type": "email_action",
                    "action_name": "test_mail"
                }
            ]
        }
    }

    mock_email_action = MagicMock()
    mock_email_action.action_name = "test_mail"
    mock_email_action.from_email.value = "from@test.com"
    mock_email_action.to_email.value = ["to@test.com"]
    mock_email_action.subject = "Test subject"
    mock_email_action.response = "Test body"
    mock_email_action.bot = "test_bot"

    with patch("subprocess.Popen", return_value=mock_process), \
         patch(
             "kairon.shared.analytics.analytics_pipeline_processor.EmailActionConfig.objects"
         ) as mock_objects, \
         patch(
             "kairon.shared.pyscript.callback_pyscript_utils.CallbackScriptUtility.send_email",
             side_effect=Exception("Email failed")
         ), \
         patch(
             "kairon.shared.analytics.analytics_pipeline_processor.logger"
         ) as mock_logger:

        mock_objects.return_value.first.return_value = mock_email_action
        result = runner.execute("x=1", predefined_objects=predefined_objects)
        assert result == {"a": 1}
        mock_logger.exception.assert_any_call(
            "triggering email failed on success case"
        )



@pytest.mark.parametrize("action_name", ["test_mail", "test_mail_fixed"])
def test_execute_triggers_email_on_failure_condition(action_name):
    runner = AnalyticsRunner()
    mock_process = MagicMock()
    mock_process.communicate.return_value = ('{"a":1}', "")
    mock_process.returncode = 1

    predefined_objects = {
        "slot": {"bot": "test_bot"},
        "config": {
            "triggers": [
                {
                    "condition": "failure",
                    "action_type": "email_action",
                    "action_name": action_name
                }
            ]
        }
    }

    with patch("subprocess.Popen", return_value=mock_process), \
         patch(
             "kairon.shared.analytics.analytics_pipeline_processor.AnalyticsPipelineProcessor.trigger_email"
         ) as mock_trigger_email:
        with pytest.raises(AppException) as exc:
            runner.execute("x=1", predefined_objects=predefined_objects)
        assert "Execution error" in str(exc.value)
        mock_trigger_email.assert_called_once_with(
            predefined_objects["config"]["triggers"],
            TriggerCondition.failure.value,
            "test_bot"
        )


def test_analytics_runner_cleanup_datetime():
    runner = AnalyticsRunner()

    from datetime import datetime, date
    dt = datetime(2021, 5, 17, 8, 9, 10)
    d = date(2021, 5, 17)

    worker_output = json.dumps({
        "success": True,
        "data": {
            "dt": str(dt),
            "d": str(d)
        }
    })

    mock_process = MagicMock()
    mock_process.communicate.return_value = (worker_output, "")
    mock_process.returncode = 0

    with patch("subprocess.Popen", return_value=mock_process):
        result = runner.execute("pass", predefined_objects={"slot": {"bot": "botid"}})

    assert result['data']["dt"] == str(dt)
    assert result['data']["d"] == str(d)


def test_analytics_runner_execution_error():
    runner = AnalyticsRunner()

    error_json = json.dumps({
        "success": False,
        "error": "Runtime failure",
        "trace": "stacktrace..."
    })

    mock_process = MagicMock()
    mock_process.communicate.return_value = (error_json, "")
    mock_process.returncode = 1

    with patch("subprocess.Popen", return_value=mock_process):
        with pytest.raises(AppException) as exc:
            runner.execute("raise Exception()", predefined_objects={"slot": {"bot": "botid"}})

    assert "Execution error" in str(exc.value)


def test_analytics_runner_sends_safe_globals():
    runner = AnalyticsRunner()

    mock_process = MagicMock()
    mock_process.communicate.return_value = (
        json.dumps({"success": True, "data": {}}),
        ""
    )
    mock_process.returncode = 0

    with patch("subprocess.Popen", return_value=mock_process) as popen_mock:
        runner.execute("x=1", predefined_objects={"slot": {"bot": "abc"}})

        sent_input = popen_mock.return_value.communicate.call_args[1]["input"]
        payload = json.loads(sent_input)

    assert "safe_globals" in payload
    assert "add_data" in payload["safe_globals"]
    assert payload["rpc"] and "add_data" in payload["rpc"]
    assert "httpx" in payload["safe_globals"]
    assert "requests" not in payload["safe_globals"]


def test_analytics_runner_parses_worker_output():
    runner = AnalyticsRunner()

    output = json.dumps({"success": True, "data": {"a": 100}})

    mock_process = MagicMock()
    mock_process.communicate.return_value = (output, "")
    mock_process.returncode = 0

    with patch("subprocess.Popen", return_value=mock_process):
        result = runner.execute("a=100", predefined_objects={"slot": {"bot": "xx"}})

    print(result)
    assert result['success'] == True
    assert result['data']['a'] == 100

@pytest.mark.asyncio
@responses.activate
@patch("kairon.shared.chat.user_media.UserMedia.get_media_content_buffer")
async def test_get_media_content(mock_get_buffer):
    media_id = "0196c9efbf547b81a66ba2af7b72d5ba"
    bsp_type = "360dialog"
    expected_external_media_id = "abc123"
    bot = "682323a603ec3be7dcaa75bc"

    UserMediaData(
        media_id="0196c9efbf547b81a66ba2af7b72d5ba",
        filename="whataspp_360_885215267637065.jpg",
        extension=".jpg",
        upload_status="Completed",
        upload_type="user",
        filesize=410484,
        additional_info={"description": "Issue description", "phone_number": "919876543210"},
        sender_id="mahesh.sattala@digite.com",
        bot="682323a603ec3be7dcaa75bc",
        timestamp=datetime(2026, 2, 20, 5, 37, 17, 59000),
        media_url="https://uat-kairon-upload.s3.amazonaws.com/user_media/698431b7f85e2534c76f5034/919515991685_019c74a78760760fa2c08e4da2ce35c1_whataspp_360_885215267637065.jpeg",
        output_filename="user_media/698431b7f85e2534c76f5034/919515991685_019c74a78760760fa2c08e4da2ce35c1_whataspp_360_885215267637065.jpeg",
    ).save()

    BotSettings(
        bot=bot,
        user="mahesh.sattala@digite.com",
        whatsapp="360dialog",
        timestamp=datetime.utcnow()
    ).save()

    Channels(
        bot=bot,
        connector_type="whatsapp",
        config={
            "client_name": "dummy",
            "client_id": "dummy",
            "channel_id": "dummy",
            "api_key": "dummy_token",
            "partner_id": "dummy",
            "waba_account_id": "dummy",
            "bsp_type": "360dialog"
        },
        user="test@example.com",
        timestamp=datetime.utcnow()
    ).save()

    expected_media_bytes = b'%IMG-1.4 mock content'

    mock_buffer_value = (
        io.BytesIO(b"%IMG-1.4 mock content"),
        "whataspp_360_885215267637065.jpg",
        ".jpg",
    )

    mock_get_buffer.return_value = mock_buffer_value

    media_bytes = await PyscriptUtility.get_media_content_bytes(bot, bsp_type, media_id)
    assert media_bytes == expected_media_bytes

    UserMediaData.objects().delete()
    BotSettings.objects().delete()
    Channels.objects().delete()



@pytest.mark.asyncio
async def test_get_media_content_not_found():
    media_id = "non_existing_media_id"
    bsp_type = "360dialog"
    bot = "682323a603ec3be7dcaa75bc"

    with pytest.raises(AppException) as exc_info:
        await PyscriptUtility.get_media_content_bytes(bot, bsp_type, media_id)

    assert str(exc_info.value) == f"UserMediaData not found for media_id: {media_id}"


@pytest.mark.asyncio
async def test_get_media_content_rejects_other_bot(monkeypatch):
    media_id = "other-tenant-media"
    caller = "bot-caller"
    other = "bot-other"
    UserMediaData(
        media_id=media_id,
        filename="secret.bin",
        extension=".bin",
        upload_status="Completed",
        upload_type="user",
        sender_id="owner",
        bot=other,
        output_filename="other/secret.bin",
    ).save()
    UserMediaData(
        media_id=media_id,
        filename="mine.bin",
        extension=".bin",
        upload_status="Completed",
        upload_type="user",
        sender_id="caller",
        bot=caller,
        output_filename="caller/mine.bin",
    ).save()
    BotSettings(
        bot=caller,
        user="test@example.com",
        whatsapp="360dialog",
        timestamp=datetime.utcnow(),
    ).save()
    Channels(
        bot=caller,
        connector_type="whatsapp",
        config={
            "client_name": "dummy",
            "client_id": "dummy",
            "channel_id": "dummy",
            "api_key": "dummy_token",
            "partner_id": "dummy",
            "waba_account_id": "dummy",
            "bsp_type": "360dialog",
        },
        user="test@example.com",
        timestamp=datetime.utcnow(),
    ).save()
    seen = {}

    def fake_download(bucket, name):
        seen["name"] = name
        return io.BytesIO(b"caller-bytes")

    monkeypatch.setattr(
        "kairon.shared.chat.user_media.CloudUtility.download_file_to_memory",
        fake_download,
    )
    try:
        media_bytes = await PyscriptUtility.get_media_content_bytes(caller, "360dialog", media_id)
        assert media_bytes == b"caller-bytes"
        assert seen["name"] == "caller/mine.bin"

        UserMediaData.objects(bot=caller, media_id=media_id).delete()
        seen.clear()
        with pytest.raises(AppException, match="UserMediaData not found"):
            await PyscriptUtility.get_media_content_bytes(caller, "360dialog", media_id)
        assert seen == {}
    finally:
        UserMediaData.objects().delete()
        Channels.objects().delete()
        BotSettings.objects().delete()


@pytest.mark.asyncio
@patch("kairon.shared.chat.processor.ChatDataProcessor.get_channel_config")
async def test_get_media_content_channel_not_configured(mock_get_channel_config):
    media_id = "0196c9efbf547b81a66ba2af7b72d5ba"
    bsp_type = "360dialog"
    bot = "682323a603ec3be7dcaa75bc"

    mock_get_channel_config.return_value = {}

    UserMediaData(
        media_id=media_id,
        filename="whataspp_360_885215267637065.jpg",
        extension=".jpg",
        upload_status="Completed",
        upload_type="user",
        filesize=410484,
        additional_info={"description": "Issue description", "phone_number": "919876543210"},
        sender_id="mahesh.sattala@digite.com",
        bot="682323a603ec3be7dcaa75bc",
        timestamp=datetime(2026, 2, 20, 5, 37, 17, 59000),
        media_url="https://uat-kairon-upload.s3.amazonaws.com/user_media/698431b7f85e2534c76f5034/919515991685_019c74a78760760fa2c08e4da2ce35c1_whataspp_360_885215267637065.jpeg",
        output_filename="user_media/698431b7f85e2534c76f5034/919515991685_019c74a78760760fa2c08e4da2ce35c1_whataspp_360_885215267637065.jpeg",
    ).save()

    with pytest.raises(AppException) as exc_info:
        await PyscriptUtility.get_media_content_bytes(bot, bsp_type, media_id)

    assert str(
        exc_info.value) == f"Channel config not found for bot: {bot}, connector_type: whatsapp, bsp_type: {bsp_type}"
    UserMediaData.objects().delete()

@pytest.mark.asyncio
async def test_get_media_content_access_token_not_found():
    media_id = "0196c9efbf547b81a66ba2af7b72d5ba"
    bsp_type = "360dialog"
    bot = "682323a603ec3be7dcaa75bc"

    UserMediaData(
        media_id=media_id,
        filename="whataspp_360_885215267637065.jpg",
        extension=".jpg",
        upload_status="Completed",
        upload_type="user",
        filesize=410484,
        additional_info={"description": "Issue description", "phone_number": "919876543210"},
        sender_id="mahesh.sattala@digite.com",
        bot="682323a603ec3be7dcaa75bc",
        timestamp=datetime(2026, 2, 20, 5, 37, 17, 59000),
        media_url="https://uat-kairon-upload.s3.amazonaws.com/user_media/698431b7f85e2534c76f5034/919515991685_019c74a78760760fa2c08e4da2ce35c1_whataspp_360_885215267637065.jpeg",
        output_filename="user_media/698431b7f85e2534c76f5034/919515991685_019c74a78760760fa2c08e4da2ce35c1_whataspp_360_885215267637065.jpeg",
    ).save()

    BotSettings(
        bot=bot,
        user="mahesh.sattala@digite.com",
        whatsapp="360dialog",
        timestamp=datetime.utcnow()
    ).save()

    Channels(
        bot=bot,
        connector_type="whatsapp",
        config={
            "client_name": "dummy",
            "client_id": "dummy",
            "channel_id": "dummy",
            "api_key": "",
            "partner_id": "dummy",
            "waba_account_id": "dummy",
            "bsp_type": "360dialog"
        },
        user="test@example.com",
        timestamp=datetime.utcnow()
    ).save()

    with pytest.raises(AppException) as exc_info:
        await PyscriptUtility.get_media_content_bytes(bot, bsp_type, media_id)

    assert str(
        exc_info.value) == "API key (access token) not found in channel config"

    UserMediaData.objects().delete()
    BotSettings.objects().delete()
    Channels.objects().delete()

@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMedia.get_media_content_buffer")
async def test_get_media_content_file_stream_not_found(mock_get_buffer):
    media_id = "0196c9efbf547b81a66ba2af7b72d5ba"
    bsp_type = "360dialog"
    bot = "682323a603ec3be7dcaa75bc"

    UserMediaData(
        media_id=media_id,
        filename="whataspp_360_885215267637065.jpg",
        extension=".jpg",
        upload_status="Completed",
        upload_type="user",
        filesize=410484,
        additional_info={"description": "Issue description", "phone_number": "919876543210"},
        sender_id="mahesh.sattala@digite.com",
        bot="682323a603ec3be7dcaa75bc",
        timestamp=datetime(2026, 2, 20, 5, 37, 17, 59000),
        media_url="https://uat-kairon-upload.s3.amazonaws.com/user_media/698431b7f85e2534c76f5034/919515991685_019c74a78760760fa2c08e4da2ce35c1_whataspp_360_885215267637065.jpeg",
        output_filename="user_media/698431b7f85e2534c76f5034/919515991685_019c74a78760760fa2c08e4da2ce35c1_whataspp_360_885215267637065.jpeg",
    ).save()

    BotSettings(
        bot=bot,
        user="mahesh.sattala@digite.com",
        whatsapp="360dialog",
        timestamp=datetime.utcnow()
    ).save()

    Channels(
        bot=bot,
        connector_type="whatsapp",
        config={
            "client_name": "dummy",
            "client_id": "dummy",
            "channel_id": "dummy",
            "api_key": "dummy_token",
            "partner_id": "dummy",
            "waba_account_id": "dummy",
            "bsp_type": "360dialog"
        },
        user="test@example.com",
        timestamp=datetime.utcnow()
    ).save()

    mock_get_buffer.return_value = (None, None, None)

    with pytest.raises(AppException) as exc_info:
        await PyscriptUtility.get_media_content_bytes(bot, bsp_type, media_id)

    assert str(exc_info.value) == "File stream not found"

    UserMediaData.objects().delete()
    BotSettings.objects().delete()
    Channels.objects().delete()


def test_format_script_error_includes_line_details():
    src_code = "x = 1\nraise ValueError('test error')"

    try:
        exec(compile(src_code, "<inline code>", "exec"), {})
    except ValueError as exc:
        result = PyScriptRunner._format_script_error(src_code, exc)

    assert "Script execution error: test error" in result
    assert "Error on Line 2" in result
    assert "Code: raise ValueError('test error')" in result
    assert "Detail: ValueError: test error" in result


def test_format_script_error_without_inline_traceback():
    src_code = "x = 1\nraise ValueError('test error')"

    try:
        raise ValueError("test error")
    except ValueError as exc:
        result = PyScriptRunner._format_script_error(src_code, exc)

    assert result == "Script execution error: test error"


def test_format_script_error_when_source_line_missing():
    src_code = ""

    try:
        exec(compile("raise ValueError('test error')", "<inline code>", "exec"), {})
    except ValueError as exc:
        result = PyScriptRunner._format_script_error(src_code, exc)

    assert "Script execution error: test error" in result
    assert "Error on Line 1" in result
    assert "Code: " in result
    assert "Detail: ValueError: test error" in result

def test_format_script_error_for_compiler_error():
    src_code = "x = 1\nreturn x"

    try:
        compile(
            src_code,
            "<inline code>",
            "exec"
        )
    except SyntaxError as exc:
        result = PyScriptRunner._format_script_error(src_code, exc)

    assert "Script execution error:" in result
    assert "Error on Line 2" in result
    assert "Code: return x" in result
    assert "Detail: SyntaxError:" in result


def test_send_waba_message_bsp_routes_via_channel_config():
    payload = {"to": "12345", "type": "text", "text": {"body": "hello"}}
    config = {"bsp_type": "gupshup", "app_id": "app1", "partner_app_token": "key"}
    bsp_class = MagicMock()
    bsp_class.send_waba_message_bsp.return_value = {"ok": True}
    with patch("kairon.shared.chat.processor.ChatDataProcessor.get_channel_config",
               return_value={"config": config}) as mock_cfg, \
            patch("kairon.shared.channels.whatsapp.bsp.factory.BusinessServiceProviderFactory.get_instance",
                  return_value=bsp_class) as mock_get:
        result = PyscriptUtility.send_waba_message_bsp(payload, "bot123", {})
    mock_cfg.assert_called_once_with("whatsapp", "bot123", mask_characters=False)
    mock_get.assert_called_once_with("gupshup")
    bsp_class.send_waba_message_bsp.assert_called_once_with(payload, config)
    assert result == {"ok": True}


def test_send_waba_message_bsp_no_channel_config():
    from mongoengine import DoesNotExist
    with patch("kairon.shared.chat.processor.ChatDataProcessor.get_channel_config", side_effect=DoesNotExist):
        with pytest.raises(AppException, match="BSP channel config not found"):
            PyscriptUtility.send_waba_message_bsp({}, "bot123", {})


def test_bsp_360dialog_send_waba_message_bsp():
    from kairon.shared.channels.whatsapp.bsp.dialog360 import BSP360Dialog
    payload = {"to": "12345"}
    with patch("kairon.shared.channels.whatsapp.bsp.dialog360.Utility.execute_http_request",
               return_value={"messages": [{"id": "abc"}]}) as mock_exec:
        result = BSP360Dialog.send_waba_message_bsp(payload, {"api_key": "k"})
    assert result == {"messages": [{"id": "abc"}]}
    assert mock_exec.call_args.kwargs["request_method"] == "POST"
    assert mock_exec.call_args.kwargs["http_url"].endswith("/messages")
    assert mock_exec.call_args.kwargs["headers"]["D360-API-KEY"] == "k"
    assert mock_exec.call_args.kwargs["request_body"] == payload


def test_bsp_gupshup_send_waba_message_bsp():
    from kairon.shared.channels.whatsapp.bsp.gupshup import BSPGupshup
    payload = {"to": "12345"}
    with patch("kairon.shared.channels.whatsapp.bsp.gupshup.Utility.execute_http_request",
               return_value={"status": "submitted"}) as mock_exec:
        result = BSPGupshup.send_waba_message_bsp(payload, {"app_id": "app1", "partner_app_token": "k"})
    assert result == {"status": "submitted"}
    assert mock_exec.call_args.kwargs["request_method"] == "POST"
    assert mock_exec.call_args.kwargs["http_url"].endswith("/partner/app/app1/v3/message")
    assert mock_exec.call_args.kwargs["headers"]["Authorization"] == "k"
    assert mock_exec.call_args.kwargs["request_body"] == payload


def test_bsp_gupshup_send_waba_message_bsp_missing_config():
    from kairon.shared.channels.whatsapp.bsp.gupshup import BSPGupshup
    with pytest.raises(AppException, match="app_id and partner_app_token are required"):
        BSPGupshup.send_waba_message_bsp({}, {"app_id": "app1"})

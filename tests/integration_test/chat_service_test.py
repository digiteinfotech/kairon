import asyncio
from io import BytesIO

import bson.int64
import ujson as json
import os
import time
from datetime import datetime, timedelta
from unittest import mock
from urllib.parse import urlencode, quote_plus

from rasa.utils.endpoints import EndpointConfig
from kairon.shared.utils import Utility

os.environ["system_file"] = "./tests/testing_data/system.yaml"
os.environ["ASYNC_TEST_TIMEOUT"] = "3600"
Utility.load_environment()

Utility.load_system_metadata()

from kairon.shared.live_agent.live_agent import LiveAgentHandler

import pytest
import responses
from unittest.mock import patch, Mock, AsyncMock, MagicMock
from mongoengine import connect
from slack_sdk.web.slack_response import SlackResponse
from starlette.exceptions import HTTPException
from starlette.testclient import TestClient

from kairon.api.models import RegisterAccount
from kairon.chat.agent.agent import KaironAgent
from kairon.chat.agent.message_processor import KaironMessageProcessor
from kairon.chat.handlers.channels.messenger import MessengerHandler, InstagramHandler
from rasa.core.tracker_store import SerializedTrackerAsDict
from kairon.chat.server import app
from kairon.chat.utils import ChatUtils
from kairon.exceptions import AppException
from kairon.shared.account.activity_log import UserActivityLogger
from kairon.shared.account.processor import AccountProcessor
from kairon.shared.auth import Authentication
from kairon.shared.chat.processor import ChatDataProcessor
from kairon.shared.constants import UserActivityType
from kairon.shared.data.constant import INTEGRATION_STATUS, ACCESS_ROLES
from kairon.shared.data.constant import TOKEN_TYPE
from kairon.shared.data.data_objects import BotSettings
from kairon.shared.data.processor import MongoProcessor
from kairon.shared.live_agent.processor import LiveAgentsProcessor
from kairon.shared.metering.constants import MetricType
from kairon.shared.metering.metering_processor import MeteringProcessor
from kairon.train import start_training
from deepdiff import DeepDiff

# The use-case yaml and the stored bot config keep their epochs.
# This is only the file rasa trains for these chat tests.
# Each bot trains on its own. The two archives are not shared.
_FAST_CHAT_CONFIG = (
    "recipe: default.v1\n"
    "language: en\n"
    "pipeline:\n"
    "- name: KeywordIntentClassifier\n"
    "- name: FallbackClassifier\n"
    "  threshold: 0.3\n"
    "policies:\n"
    "- name: MemoizationPolicy\n"
    "- name: RulePolicy\n"
)


def _tolerant_keyword_map(self):
    # Rasa pops the same overlapping keyword once per longer example.
    import re

    re_flag = 0 if self.case_sensitive else re.IGNORECASE
    ambiguous = []
    for keyword1, intent1 in self.intent_keyword_map.items():
        for keyword2, intent2 in self.intent_keyword_map.items():
            if (
                re.search(r"\b" + keyword1 + r"\b", keyword2, flags=re_flag)
                and intent1 != intent2
            ):
                ambiguous.append(keyword1)
    for keyword in ambiguous:
        self.intent_keyword_map.pop(keyword, None)


def _fast_chat_train(*args, **kwargs):
    from rasa.api import train as rasa_train
    from rasa.nlu.classifiers.keyword_intent_classifier import KeywordIntentClassifier

    original_validate = KeywordIntentClassifier._validate_keyword_map
    KeywordIntentClassifier._validate_keyword_map = _tolerant_keyword_map
    config_path = kwargs.get("config")
    if config_path is None and len(args) > 1:
        config_path = args[1]
    if isinstance(config_path, str) and os.path.isfile(config_path):
        with open(config_path, "w") as config_file:
            config_file.write(_FAST_CHAT_CONFIG)
    core_args = dict(kwargs.get("core_additional_arguments") or {})
    core_args["augmentation_factor"] = 0
    kwargs["core_additional_arguments"] = core_args
    try:
        return rasa_train(*args, **kwargs)
    finally:
        KeywordIntentClassifier._validate_keyword_map = original_validate
from kairon.shared.concurrency.actors.factory import ActorFactory

connect(**Utility.mongoengine_connection())

loop = asyncio.new_event_loop()
loop.run_until_complete(
    AccountProcessor.account_setup(
        RegisterAccount(
            **{
                "email": "test@chat.com",
                "first_name": "Test",
                "last_name": "Chat",
                "password": "testChat@12",
                "confirm_password": "testChat@12",
                "account": "ChatTesting",
                "accepted_privacy_policy": True,
                "accepted_terms": True,
                "accepted_ai_guidelines": True
            }
        ).dict()
    )
)
loop.run_until_complete(
    AccountProcessor.account_setup(
        RegisterAccount(
            **{
                "email": "test1@chat.com",
                "first_name": "Test",
                "last_name": "Chat",
                "password": "testChat@12",
                "confirm_password": "testChat@12",
                "account": "ChatTesting1",
                "accepted_privacy_policy": True,
                "accepted_terms": True,
                "accepted_ai_guidelines": True
            }
        ).dict()
    )
)
loop.run_until_complete(
    AccountProcessor.account_setup(
        RegisterAccount(
            **{
                "email": "resetpaswrd@chat.com",
                "first_name": "Reset",
                "last_name": "Password",
                "password": "resetPswrd@12",
                "confirm_password": "resetPswrd@12",
                "account": "ResetPassword",
                "accepted_privacy_policy": True,
                "accepted_terms": True,
                "accepted_ai_guidelines": True
            }
        ).dict()
    )
)
AccountProcessor.add_bot("Hi-Hello", AccountProcessor.get_complete_user_details("resetpaswrd@chat.com")["account"],
                         "test@chat.com")[
    "_id"
].__str__()

token, _, _, _ = Authentication.authenticate("test@chat.com", "testChat@12")
token_type = "Bearer"
user = AccountProcessor.get_complete_user_details("test@chat.com")
bot = AccountProcessor.add_bot("Hi-Hello", user["account"], "test@chat.com")[
    "_id"
].__str__()
loop.run_until_complete(
    MongoProcessor().save_from_path(
        "./tests/testing_data/use-cases/Hi-Hello-GPT", bot, user="test@chat.com"
    )
)
bot_account = user["account"]
chat_client_config = (
    MongoProcessor().get_chat_client_config(bot, "test@chat.com").to_mongo().to_dict()
)
with patch("kairon.train.train", _fast_chat_train):
    start_training(bot, "test@chat.com")
bot2 = AccountProcessor.add_bot("testChat2", user["account"], "test@chat.com")[
    "_id"
].__str__()
loop.run_until_complete(
    MongoProcessor().save_from_path(
        "./tests/testing_data/use-cases/Hi-Hello", bot2, user="test@chat.com"
    )
)
with patch("kairon.train.train", _fast_chat_train):
    start_training(bot2, "test@chat.com")
bot3 = AccountProcessor.add_bot("testChat3", user["account"], "test@chat.com")[
    "_id"
].__str__()

with patch("slack_sdk.web.client.WebClient.team_info") as mock_slack_team_info:
    mock_slack_team_info.return_value = SlackResponse(
        client=None,
        http_verb="POST",
        api_url="https://slack.com/api/team.info",
        req_args={},
        data={
            "ok": True,
            "team": {
                "id": "T03BNQE7HLY",
                "name": "helicopter",
                "avatar_base_url": "https://ca.slack-edge.com/",
                "is_verified": False,
            },
        },
        headers=dict(),
        status_code=200,
    ).validate()
    ChatDataProcessor.save_channel_config(
        {
            "connector_type": "slack",
            "config": {
                "bot_user_oAuth_token": "xoxb-801939352912-801478018484-v3zq6MYNu62oSs8vammWOY8K",
                "slack_signing_secret": "79f036b9894eef17c064213b90d1042b",
                "client_id": "sdfghj34567890",
                "client_secret": "asdf3456789gfghjkl",
                "is_primary": True,
            },
        },
        bot,
        user="test@chat.com",
    )
ChatDataProcessor.save_channel_config(
    {
        "connector_type": "whatsapp",
        "config": {
            "app_secret": "jagbd34567890",
            "access_token": "ERTYUIEFDGHGFHJKLFGHJKGHJ",
            "verify_token": "valid",
            "phone_number": "1234567890",
        },
    },
    bot,
    user="test@chat.com",
)
settings = BotSettings.objects(bot=bot2, status=True).get()
settings.whatsapp = "360dialog"
settings.save()

ChatDataProcessor.save_channel_config(
    {
        "connector_type": "whatsapp",
        "config": {
            "client_name": "kairon",
            "client_id": "skds23Ga",
            "channel_id": "dfghjkl",
            "partner_id": "test_partner",
            "bsp_type": "360dialog",
            "api_key": "kHCwksdsdsMVYVx0doabaDyRLUQJUAK",
            "waba_account_id": "Cyih7GWA",
        },
    },
    bot2,
    user="test@chat.com",
)
responses.start()
encoded_url = urlencode(
    {"url": f"https://test@test.com/api/bot/telegram/{bot}/test"}, quote_via=quote_plus
)
responses.add(
    "GET",
    json={"result": True},
    url=f"https://api.telegram.org/botxoxb-801939352912-801478018484/setWebhook?{encoded_url}",
)
Utility.environment["model"]["agent"][
    "url"
] = "https://test@test.com/api/bot/telegram/tests/test"


def __mock_endpoint(*args):
    return f"https://test@test.com/api/bot/telegram/{bot}/test"


with patch(
        "kairon.shared.data.utils.DataUtility.get_channel_endpoint", __mock_endpoint
):
    ChatDataProcessor.save_channel_config(
        {
            "connector_type": "telegram",
            "config": {
                "access_token": "xoxb-801939352912-801478018484",
                "username_for_bot": "test",
            },
        },
        bot,
        user="test@chat.com",
    )
ChatDataProcessor.save_channel_config(
    {"connector_type": "hangouts", "config": {"project_id": "1234568"}},
    bot,
    user="test@chat.com",
)

ChatDataProcessor.save_channel_config(
    {
        "connector_type": "business_messages",
        "config": {
            "private_key_id": "fa006e13b1e17eddf3990eede45ca6111eb74945",
            "private_key": "test_private_key",
            "client_email": "solution-provider@gbc-mahesh-mxqtkk9.iam.testaccount.com",
            "client_id": "102056160806575769486",
        },
    },
    bot,
    user="test@chat.com",
)

ChatDataProcessor.save_channel_config(
    {
        "connector_type": "messenger",
        "config": {
            "app_secret": "cdb69bc72e2ccb7a869f20cbb6b0229a",
            "page_access_token": "EAAGa50I7D7cBAJ4AmXOhYAeOOZAyJ9fxOclQmn52hBwrOJJWBOxuJNXqQ2uN667z4vLekSEqnCQf41hcxKVZAe2pAZBrZCTENEj1IBe1CHEcG7J33ZApED9Tj9hjO5tE13yckNa8lP3lw2IySFqeg6REJR3ZCJUvp2h03PQs4W5vNZBktWF3FjQYz5vMEXLPzAFIJcZApBtq9wZDZD",
            "verify_token": "kairon-messenger-token",
        },
    },
    bot,
    user="test@chat.com",
)

ChatDataProcessor.save_channel_config({"connector_type": "instagram",
                                       "config": {
                                           "app_secret": "cdb69bc72e2ccb7a869f20cbb6b0229a",
                                           "page_access_token": "EAAGa50I7D7cBAJ4AmXOhYAeOOZAyJ9fxOclQmn52hBwrOJJWBOxuJNXqQ2uN667z4vLekSEqnCQf41hcxKVZAe2pAZBrZCTENEj1IBe1CHEcG7J33ZApED9Tj9hjO5tE13yckNa8lP3lw2IySFqeg6REJR3ZCJUvp2h03PQs4W5vNZBktWF3FjQYz5vMEXLPzAFIJcZApBtq9wZDZD",
                                           "verify_token": "kairon-instagram-token",
                                           "static_comment_reply": "Thank You, Check your dm!",
                                           "is_dev": True,
                                           "post_config": {
                                                '17859719991451845': {
                                                    "keywords": ["offer", "discount"],
                                                    "comment_reply": "Grab our latest offers and discounts on shoes before they run out!"
                                                },
                                                '17859719991451973': {
                                                    "keywords": ["hi", "price"],
                                                    "comment_reply": "Hi there! Yes, we offer the best prices on premium quality shoes!"
                                                },
                                                '17859719991451321': {
                                                    "keywords": ["hello", "offer"]
                                                }
                                            },
                                       }
                                       },
                                      bot, user="test@chat.com")

ChatDataProcessor.save_channel_config(
    {
        "connector_type": "line",
        "config": {
            "channel_secret": "gAAAAABl8EZIcRrJMpxsgEiYK-M3sw2-k8deqiGPkuM1at4Y4hXN6wwD8SlxLaH1YGazfANEwZ9jd4nuILZQPIFIjOHDU6wCOpcOo4HxDpWWS5DJALXOl92Ez2DBIn8GTslg32PIDUv5",
            "channel_access_token": "gAAAAABl8EZISp9iqFhvOMgrfj1DZzDPPwLOD4_jJtgKDyTPKtEmNz1gYAIPVWU9Q_KjakEC81PdOuvOWju3gZm67jU-rvBxgMacW6kM7qgvFClZThlZEXl9Z01fxo-1BPnvAkCdDmbPUgaM1tvT77QlobDN_IDEXNlc3q-bo3PsvO0mYe29lwqvCkyFUnpdZRCqnHWtyL2qhARX18xS0SBr_c8jlQ8sUs_IcVozBlva4nUmZLWIo496jKtXObHRpVcrMJCqlu9oJ2tAtaT84KVO_q9VK_xHduU9Gu95EStehvamLMyC78k="
        }
    },
    bot,
    user="test@chat.com",
)
responses.stop()


def __mock_getbusinessdata_workingenabled(*args, **kwargs):
    business_workingdata = json.load(
        open("tests/testing_data/live_agent/business_working_data.json")
    )
    output_json = business_workingdata.get("working_enabled_true")
    return output_json


def __mock_getbusinessdata_workingdisabled(*args, **kwargs):
    business_workingdata = json.load(
        open("tests/testing_data/live_agent/business_working_data.json")
    )
    output_json = business_workingdata.get("working_enabled_false")
    return output_json


def __mock_validate_businessworkinghours(*args, **kwargs):
    return False


def __mock_validate_businessworkinghours_true(*args, **kwargs):
    return True


def mock_agent_response(*args, **kwargs):
    return {
        "nlu": {
            "text": "!@#$%^&*()",
            "intent": {"name": "nlu_fallback", "confidence": 0.7},
            "entities": [],
            "intent_ranking": [
                {"name": "nlu_fallback", "confidence": 0.7},
                {
                    "id": 7699795435555413769,
                    "name": "bot_challenge",
                    "confidence": 0.3011210560798645,
                },
                {
                    "id": -8614851775639803374,
                    "name": "mood_unhappy",
                    "confidence": 0.28137511014938354,
                },
                {
                    "id": -7686226624851022724,
                    "name": "deny",
                    "confidence": 0.2647826075553894,
                },
                {
                    "id": -963050110453472522,
                    "name": "affirm",
                    "confidence": 0.0759304016828537,
                },
                {
                    "id": -4665925488010208305,
                    "name": "goodbye",
                    "confidence": 0.028776828199625015,
                },
                {
                    "id": -8510124799033185183,
                    "name": "mood_great",
                    "confidence": 0.025189757347106934,
                },
                {
                    "id": 7378347921649253395,
                    "name": "greet",
                    "confidence": 0.022824246436357498,
                },
            ],
            "response_selector": {
                "all_retrieval_intents": [],
                "default": {
                    "response": {
                        "id": None,
                        "responses": None,
                        "response_templates": None,
                        "confidence": 0.0,
                        "intent_response_key": None,
                        "utter_action": "utter_None",
                        "template_name": "utter_None",
                    },
                    "ranking": [],
                },
            },
            "slots": [
                "kairon_action_response: None",
                "bot: 6275ebcba06e09a1b818c70a",
                "session_started_metadata: None",
            ],
        },
        "action": [
            {"action_name": "utter_please_rephrase"},
            {"action_name": "action_listen"},
        ],
        "response": [
            {
                "recipient_id": "test@chat.com",
                "text": "I'm sorry, I didn't quite understand that. Could you rephrase?",
            }
        ],
        "events": None,
    }


client = TestClient(app)


def test_index():
    response = client.get("/")
    response = response.json()
    assert response["error_code"] == 0
    assert response["message"] == "Chat server running!"


def test_healthcheck():
    response = client.get("/healthcheck")
    response = response.json()
    assert response["error_code"] == 0
    assert response["message"] == "health check ok"


def test_get_chat_client_config():
    response = client.get(
        f"/api/bot/{bot}/chat/client/config/{token}",
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"]
    assert Utility.check_empty_string(actual["message"])


def test_get_chat_client_config_exception():
    response = client.get(
        f"/api/bot/{bot}/chat/client/config/invalid_token",
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] == 422
    assert actual["data"] is None
    assert actual["message"] == "Invalid token"


def test_get_chat_client_config_raise_error():
    with patch.object(MongoProcessor, "get_client_config_using_uid") as mocked:
        mocked.side_effect = HTTPException(status_code=404, detail="404 Not Found")
        response = client.get(
            f"/api/bot/{bot}/chat/client/config/{token}",
        )
        actual = response.json()
        assert not actual["success"]
        assert actual["error_code"] == 404
        assert actual["data"] is None
        assert actual["message"] == "404 Not Found"


def test_get_chat_client_config_with_invalid_domain():
    with patch.object(Utility, "validate_request") as validate_request_mock:
        validate_request_mock.return_value = False
        response = client.get(
            f"/api/bot/{bot}/chat/client/config/{token}",
        )
        actual = response.json()
        assert not actual["success"]
        assert actual["error_code"] == 403
        assert actual["data"] is None
        assert not Utility.check_empty_string(actual["message"])
        assert actual["message"] == "Domain not registered for kAIron client"


def test_line_invalid_auth():
    response = client.post(
        f"/api/bot/line/{bot}/123",
        json={
            'destination': 'U9585aa48237a7eac0eec0d9fd1e44048',
            'events': [{'type': 'message', 'message': {
                'type': 'text',
                'id': '497795501991919946',
                'quoteToken': '7J9IwpN5coZ5HB0dVeUwR-lBU38c9ZPrvwzEfuXAGw6xkaJa2bZQji910C8QsdbNt9_w0Zw_24k2UVntqqBWy15U4-ofAMQFRqyKFnYqupwSqdm25gavGt0NcyqG8VJZ5E_ukYZqjidnE7h63FIj0g',
                'text': 'Hi'},
                        'webhookEventId': '01HR48X46ZZ3JD7FXNF79042NB',
                        'deliveryContext': {'isRedelivery': False}, 'timestamp': 1709540544694,
                        'source': {'type': 'user', 'userId': 'Uff93a1d599dc8355a7460f5b12b42791'},
                        'replyToken': '4b8a93c704fe42a792ff69058ecf3ec5', 'mode': 'active'}]
        }
    )
    actual = response.json()
    assert actual == {
        "data": None,
        "success": False,
        "error_code": 401,
        "message": 'Webhook url is not updated, please check. Url on line still refer old hashtoken',
    }


token_hash = '-9172378783378268257'


@patch("kairon.chat.handlers.channels.line.LineHandler.is_validate_hash")
@patch("kairon.chat.handlers.channels.line.LineHandler.validate_message_authenticity")
def test_line_no_header(
        validate_message_authenticity, is_validate_hash
):
    validate_message_authenticity.return_value = False
    is_validate_hash.return_value = True, token
    response = client.post(
        f"/api/bot/line/{bot}/{token_hash}",
        json={
            'destination': 'U9585aa48237a7eac0eec0d9fd1e44048',
            'events': [{'type': 'message', 'message': {
                'type': 'text',
                'id': '497795501991919946',
                'quoteToken': '7J9IwpN5coZ5HB0dVeUwR-lBU38c9ZPrvwzEfuXAGw6xkaJa2bZQji910C8QsdbNt9_w0Zw_24k2UVntqqBWy15U4-ofAMQFRqyKFnYqupwSqdm25gavGt0NcyqG8VJZ5E_ukYZqjidnE7h63FIj0g',
                'text': 'Hi'},
                        'webhookEventId': '01HR48X46ZZ3JD7FXNF79042NB',
                        'deliveryContext': {'isRedelivery': False}, 'timestamp': 1709540544694,
                        'source': {'type': 'user', 'userId': 'Uff93a1d599dc8355a7460f5b12b42791'},
                        'replyToken': '4b8a93c704fe42a792ff69058ecf3ec5', 'mode': 'active'}]
        }
    )
    actual = response.json()
    assert actual == 'success'
    validate_message_authenticity.assert_not_called()


@patch("kairon.chat.handlers.channels.line.LineHandler.is_validate_hash")
@patch("kairon.chat.handlers.channels.line.LineHandler.process_message")
def test_line_wrong_signature(
        process_message, is_validate_hash
):
    is_validate_hash.return_value = True, token
    response = client.post(
        f"/api/bot/line/{bot}/{token_hash}",
        json={
            'destination': 'U9585aa48237a7eac0eec0d9fd1e44048',
            'events': [{'type': 'message', 'message': {
                'type': 'text',
                'id': '497795501991919946',
                'quoteToken': '7J9IwpN5coZ5HB0dVeUwR-lBU38c9ZPrvwzEfuXAGw6xkaJa2bZQji910C8QsdbNt9_w0Zw_24k2UVntqqBWy15U4-ofAMQFRqyKFnYqupwSqdm25gavGt0NcyqG8VJZ5E_ukYZqjidnE7h63FIj0g',
                'text': 'Hi'},
                        'webhookEventId': '01HR48X46ZZ3JD7FXNF79042NB',
                        'deliveryContext': {'isRedelivery': False}, 'timestamp': 1709540544694,
                        'source': {'type': 'user', 'userId': 'Uff93a1d599dc8355a7460f5b12b42791'},
                        'replyToken': '4b8a93c704fe42a792ff69058ecf3ec5', 'mode': 'active'}]
        },
        headers={"X-Line-Signature": "wrong_signature"}
    )
    actual = response.json()
    assert actual == 'success'
    process_message.assert_not_called()


def test_business_messages_invalid_auth():
    response = client.post(
        f"/api/bot/business_messages/{bot}/123",
        json={
            "message": {
                "name": "conversations/24ab463a-a6bf-4049-b49e-cc05fb1dc384/messages/5979C5-325C-4700-BF5A-0156C39C541",
                "text": "Hello!",
                "createTime": "2023-12-04T06:30:46.034290Z",
                "messageId": "5979C547-325C-4700-BF5A-0156C39C5641",
            },
            "context": {
                "placeId": "",
                "userInfo": {
                    "displayName": "Mahesh Sattala",
                    "userDeviceLocale": "en-IN",
                },
                "resolvedLocale": "en",
            },
            "sendTime": "2023-12-04T06:30:46.662594Z",
            "conversationId": "24ab463a-a6bf-4056-b49e-aa05fb1dc384",
            "requestId": "5979C547-325C-4700-BF5A-0156C45C1541",
            "agent": "brands/bd7e3fe0-3c3e-4b3e-4759-6e46ac0412a5/agents/3cf91834-3b5e-4c4b-a632-9575f0cc3444",
        },
    )
    actual = response.json()
    assert actual == {
        "data": None,
        "success": False,
        "error_code": 401,
        "message": "Could not validate credentials",
    }


def test_business_messages_with_secret():
    response = client.post(
        f"/api/bot/business_messages/{bot}/{token}",
        headers={"Authorization": "Bearer Test"},
        json={"secret": "34983948"},
    )
    actual = response.json()
    assert actual == "34983948"


@patch(
    "kairon.chat.handlers.channels.business_messages.BusinessMessagesHandler.check_message_create_time"
)
@patch(
    "kairon.chat.handlers.channels.business_messages.BusinessMessages.process_message"
)
@patch("businessmessages.businessmessages_v1_client.BusinessmessagesV1")
def test_business_messages_with_exception(
        mock_business_messages, mock_process_message, mock_check_message_create_time
):
    mock_check_message_create_time.return_value = True
    mock_business_messages.return_value = {}
    mock_process_message.side_effect = Exception("invalid user message")
    with pytest.raises(
            Exception,
            match="Exception when trying to handle webhook for business message: invalid user message",
    ):
        client.post(
            f"/api/bot/business_messages/{bot}/{token}",
            headers={"Authorization": "Bearer Test"},
            json={
                "message": {
                    "name": "conversations/24ab463a-a6bf-4049-b49e-cc05fb1dc384/messages/5979C5-325C-4700-BF5A-0156C39C541",
                    "text": "Hello!",
                    "createTime": "2023-12-04T06:30:46.034290Z",
                    "messageId": "5979C547-325C-4700-BF5A-0156C39C5641",
                },
                "context": {
                    "placeId": "",
                    "userInfo": {
                        "displayName": "Mahesh Sattala",
                        "userDeviceLocale": "en-IN",
                    },
                    "resolvedLocale": "en",
                },
                "sendTime": "2023-12-04T06:30:46.662594Z",
                "conversationId": "24ab463a-a6bf-4056-b49e-aa05fb1dc384",
                "requestId": "5979C547-325C-4700-BF5A-0156C45C1541",
                "agent": "brands/bd7e3fe0-3c3e-4b3e-4759-6e46ac0412a5/agents/3cf91834-3b5e-4c4b-a632-9575f0cc3444",
            },
        )


def test_business_messages_with_invalid_create_time():
    response = client.post(
        f"/api/bot/business_messages/{bot}/{token}",
        headers={"Authorization": "Bearer Test"},
        json={
            "message": {
                "name": "conversations/24ab463a-a6bf-4049-b49e-cc05fb1dc384/messages/5979C5-325C-4700-BF5A-0156C39C541",
                "text": "Hello!",
                "createTime": "2023-12-04T06:30:46.034290Z",
                "messageId": "5979C547-325C-4700-BF5A-0156C39C5641",
            },
            "context": {
                "placeId": "",
                "userInfo": {
                    "displayName": "Mahesh Sattala",
                    "userDeviceLocale": "en-IN",
                },
                "resolvedLocale": "en",
            },
            "sendTime": "2023-12-04T06:30:46.662594Z",
            "conversationId": "24ab463a-a6bf-4056-b49e-aa05fb1dc384",
            "requestId": "5979C547-325C-4700-BF5A-0156C45C1541",
            "agent": "brands/bd7e3fe0-3c3e-4b3e-4759-6e46ac0412a5/agents/3cf91834-3b5e-4c4b-a632-9575f0cc3444",
        },
    )
    actual = response.json()
    assert actual == {"status": "OK"}


@patch(
    "kairon.chat.handlers.channels.business_messages.BusinessMessagesHandler.check_message_create_time"
)
@patch(
    "kairon.chat.handlers.channels.business_messages.BusinessMessages.process_message"
)
def test_business_messages_without_message(
        mock_process_message, mock_check_message_create_time
):
    mock_check_message_create_time.return_value = True
    mock_process_message.return_value = {"response": [{"text": None}]}
    response = client.post(
        f"/api/bot/business_messages/{bot}/{token}",
        headers={"Authorization": "Bearer Test"},
        json={
            "message": {
                "name": "conversations/24ab463a-a6bf-4049-b49e-cc05fb1dc384/messages/5979C5-325C-4700-BF5A-0156C39C541",
                "text": "Hello!",
                "createTime": "2023-12-04T06:30:46.034290Z",
                "messageId": "5979C547-325C-4700-BF5A-0156C39C5641",
            },
            "context": {
                "placeId": "",
                "userInfo": {
                    "displayName": "Mahesh Sattala",
                    "userDeviceLocale": "en-IN",
                },
                "resolvedLocale": "en",
            },
            "sendTime": "2023-12-04T06:30:46.662594Z",
            "conversationId": "24ab463a-a6bf-4056-b49e-aa05fb1dc384",
            "requestId": "5979C547-325C-4700-BF5A-0156C45C1541",
            "agent": "brands/bd7e3fe0-3c3e-4b3e-4759-6e46ac0412a5/agents/3cf91834-3b5e-4c4b-a632-9575f0cc3444",
        },
    )
    actual = response.json()
    assert actual == {"status": "OK"}


@patch(
    "kairon.chat.handlers.channels.business_messages.BusinessMessagesHandler.check_message_create_time"
)
@patch("kairon.chat.agent_processor.AgentProcessor.reload")
@patch("kairon.chat.agent_processor.AgentProcessor.cache_provider.get")
@patch("oauth2client.service_account.ServiceAccountCredentials.from_json_keyfile_dict")
@patch("businessmessages.businessmessages_v1_client.BusinessmessagesV1")
def test_business_messages_with_valid_data(
        mock_business_messages,
        mock_credentials,
        mock_get_agent,
        mock_reload,
        mock_check_message_create_time,
):
    mock_check_message_create_time.return_value = True
    mock_get_agent.return_value = KaironAgent
    mock_credentials.return_value = {}
    mock_business_messages.return_value = {}
    with patch.object(KaironAgent, "handle_message") as mock_agent:
        mock_agent.side_effect = mock_agent_response
        response = client.post(
            f"/api/bot/business_messages/{bot}/{token}",
            headers={"Authorization": "Bearer Test"},
            json={
                "message": {
                    "name": "conversations/24ab463a-a6bf-4049-b49e-cc05fb1dc384/messages/5979C5-325C-4700-BF5A-0156C39C541",
                    "text": "Hello!",
                    "createTime": "2023-12-04T06:30:46.034290Z",
                    "messageId": "5979C547-325C-4700-BF5A-0156C39C5641",
                },
                "context": {
                    "placeId": "",
                    "userInfo": {
                        "displayName": "Mahesh Sattala",
                        "userDeviceLocale": "en-IN",
                    },
                    "resolvedLocale": "en",
                },
                "sendTime": "2023-12-04T06:30:46.662594Z",
                "conversationId": "24ab463a-a6bf-4056-b49e-aa05fb1dc384",
                "requestId": "5979C547-325C-4700-BF5A-0156C45C1541",
                "agent": "brands/bd7e3fe0-3c3e-4b3e-4759-6e46ac0412a5/agents/3cf91834-3b5e-4c4b-a632-9575f0cc3444",
            },
        )
        actual = response.json()
        assert actual == {"status": "OK"}


def test_messenger_with_quick_reply():
    def _mock_validate_hub_signature(*args, **kwargs):
        return True

    with patch.object(MessengerHandler, "validate_hub_signature", _mock_validate_hub_signature):
        with patch.object(KaironAgent, "handle_message") as mock_agent:
            mock_agent.side_effect = mock_agent_response
            response = client.post(
                f"/api/bot/messenger/{bot}/{token}",
                headers={"Authorization": "Bearer Test"},
                json={'object': 'page', 'entry': [{'id': '193566777888505', 'time': 1709550920950, 'messaging': [
                    {'sender': {'id': '715782344534303980'},
                     'recipient': {'id': '19357777855505'},
                     'timestamp': 174739433964,
                     'message': {
                         'mid': 'm_l5_0QHbTfskfIL-rZjh_PJsdksjdlkj6VRBodfud98dXFD3-XljmN-sRqfXnAGA99uu42alStBFiOjujUog',
                         'text': '+919876543210',
                         'quick_reply': {'payload': '+919876543210'}}}]}]}
            )
            actual = response.json()
            assert actual == "success"


def test_chat():
    response = client.post(
        f"/api/bot/{bot}/chat",
        json={"data": "Hi"},
        headers={"Authorization": token_type + " " + token},
        timeout=0,
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"]
    assert Utility.check_empty_string(actual["message"])
    actual_headers = [
        (k.lower(), v)
        for k, v in response.headers.items()
        if k.lower() != "content-length"
    ]
    expected_headers = [
        ("content-type", "application/json"),
        ("server", "Secure"),
        ("strict-transport-security", "includeSubDomains; preload; max-age=31536000"),
        ("x-frame-options", "SAMEORIGIN"),
        ("x-xss-protection", "0"),
        ("x-content-type-options", "nosniff"),
        (
            "content-security-policy",
            "default-src 'self'; frame-ancestors 'self'; form-action 'self'; base-uri 'self'; connect-src 'self'; frame-src 'self'; style-src 'self' https: 'unsafe-inline'; img-src 'self' https:; script-src 'self' https: 'unsafe-inline'",
        ),
        ("referrer-policy", "no-referrer"),
        ("cache-control", "must-revalidate"),
        (
            "permissions-policy",
            "accelerometer=(), autoplay=(), camera=(), document-domain=(), encrypted-media=(), fullscreen=(), vibrate=(), geolocation=(), gyroscope=(), magnetometer=(), microphone=(), midi=(), payment=(), picture-in-picture=(), sync-xhr=(), usb=()",
        ),
        ("cross-origin-embedder-policy", "require-corp"),
        ("cross-origin-opener-policy", "same-origin"),
        ("cross-origin-resource-policy", "same-origin"),
    ]
    for header in expected_headers:
        assert header in actual_headers
    data = MeteringProcessor.get_logs(
        bot_account, metric_type=MetricType.test_chat, bot=bot
    )
    assert len(data["logs"]) > 0
    assert len(data["logs"]) == data["total"]
    assert data["logs"][0]["account"] == bot_account
    assert (
            MeteringProcessor.get_metric_count(
                bot_account, metric_type=MetricType.test_chat, channel_type="chat_client"
            )
            > 0
    )


def _wait_for_metric(account, metric_type, channel_type, timeout=120):
    deadline = time.monotonic() + timeout
    count = 0
    while True:
        count = MeteringProcessor.get_metric_count(
            account, metric_type=metric_type, channel_type=channel_type
        )
        if count > 0 or time.monotonic() >= deadline:
            return count
        time.sleep(0.25)


@responses.activate
def test_instagram_comment_with_both_static_and_post_specific_reply():
    def _mock_validate_hub_signature(*args, **kwargs):
        return True

    message = "@kairon_user_123 Hi there! Yes, we offer the best prices on premium quality shoes!"
    access_token = "EAAGa50I7D7cBAJ4AmXOhYAeOOZAyJ9fxOclQmn52hBwrOJJWBOxuJNXqQ2uN667z4vLekSEqnCQf41hcxKVZAe2pAZBrZCTENEj1IBe1CHEcG7J33ZApED9Tj9hjO5tE13yckNa8lP3lw2IySFqeg6REJR3ZCJUvp2h03PQs4W5vNZBktWF3FjQYz5vMEXLPzAFIJcZApBtq9wZDZD"
    responses.add(
        "POST",
        f"https://graph.facebook.com/v2.12/18009764417219041/replies?message={message}&access_token={access_token}",
        json={}
    )
    responses.add(
        "POST", f"https://graph.facebook.com/v2.12/me/messages?access_token={access_token}", json={}
    )
    responses.add(
        "GET", f"https://graph.facebook.com/v2.12/6489091794524304?fields=username&access_token={access_token}",
        json={"username": "kairon_user_123"}
    )

    with patch.object(LiveAgentHandler, "check_live_agent_active", _mock_check_live_agent_active):
        with patch.object(InstagramHandler, "validate_hub_signature", _mock_validate_hub_signature):
            response = client.post(
                f"/api/bot/instagram/{bot}/{token}",
                headers={"hub.verify_token": "valid"},
                json={
                    "entry": [
                        {
                            "id": "17841456706109718",
                            "time": 1707144192,
                            "changes": [
                                {
                                    "value": {
                                        "from": {
                                            "id": "6489091794524304",
                                            "username": "kairon_user_123"
                                        },
                                        "media": {
                                            "id": "17859719991451973",
                                            "media_product_type": "REELS"
                                        },
                                        "id": "18009764417219041",
                                        "text": "Hi"
                                    },
                                    "field": "comments"
                                }
                            ]
                        }
                    ],
                    "object": "instagram"
                })
            actual = response.json()
            print(f"Actual response for instagram is {actual}")
            assert actual == 'success'
            assert _wait_for_metric(user['account'], MetricType.prod_chat, "instagram") > 0


@responses.activate
@patch("kairon.shared.chat.processor.ChatDataProcessor.get_channel_config")
def test_instagram_comment_with_post_specific_reply(mock_get_config):
    def _mock_validate_hub_signature(*args, **kwargs):
        return True

    mock_get_config.return_value = {
        'bot': '689097feb37ee2678aedd0cd',
        'connector_type': 'instagram',
        'config': {
            'app_secret': 'cdb69bc72e2ccb7a869f20cbb6b0229a',
            'page_access_token': 'EAAGa50I7D7cBAJ4AmXOhYAeOOZAyJ9fxOclQmn52hBwrOJJWBOxuJNXqQ2uN667z4vLekSEqnCQf41hcxKVZAe2pAZBrZCTENEj1IBe1CHEcG7J33ZApED9Tj9hjO5tE13yckNa8lP3lw2IySFqeg6REJR3ZCJUvp2h03PQs4W5vNZBktWF3FjQYz5vMEXLPzAFIJcZApBtq9wZDZD',
            'verify_token': 'kairon-instagram-token',
            'is_dev': True,
            'post_config': {
                '17859719991451845': {
                    'keywords': ['offer', 'discount'],
                    'comment_reply': 'Grab our latest offers and discounts on shoes before they run out!'
                },
                '17859719991451973': {
                    'keywords': ['hi', 'price'],
                    'comment_reply': 'Hi there! Yes, we offer the best prices on premium quality shoes!'
                },
                '17859719991451321': {
                    'keywords': ['hello', 'offer']}}},
        'meta_config': {}
    }

    message = "@kairon_user_123 Hi there! Yes, we offer the best prices on premium quality shoes!"
    access_token = "EAAGa50I7D7cBAJ4AmXOhYAeOOZAyJ9fxOclQmn52hBwrOJJWBOxuJNXqQ2uN667z4vLekSEqnCQf41hcxKVZAe2pAZBrZCTENEj1IBe1CHEcG7J33ZApED9Tj9hjO5tE13yckNa8lP3lw2IySFqeg6REJR3ZCJUvp2h03PQs4W5vNZBktWF3FjQYz5vMEXLPzAFIJcZApBtq9wZDZD"
    responses.add(
        "POST",
        f"https://graph.facebook.com/v2.12/18009764417219041/replies?message={message}&access_token={access_token}",
        json={}
    )
    responses.add(
        "POST", f"https://graph.facebook.com/v2.12/me/messages?access_token={access_token}", json={}
    )
    responses.add(
        "GET", f"https://graph.facebook.com/v2.12/6489091794524304?fields=username&access_token={access_token}",
        json={"username": "kairon_user_123"}
    )

    with patch.object(LiveAgentHandler, "check_live_agent_active", _mock_check_live_agent_active):
        with patch.object(InstagramHandler, "validate_hub_signature", _mock_validate_hub_signature):
            response = client.post(
                f"/api/bot/instagram/{bot}/{token}",
                headers={"hub.verify_token": "valid"},
                json={
                    "entry": [
                        {
                            "id": "17841456706109718",
                            "time": 1707144192,
                            "changes": [
                                {
                                    "value": {
                                        "from": {
                                            "id": "6489091794524304",
                                            "username": "kairon_user_123"
                                        },
                                        "media": {
                                            "id": "17859719991451973",
                                            "media_product_type": "REELS"
                                        },
                                        "id": "18009764417219041",
                                        "text": "Hi"
                                    },
                                    "field": "comments"
                                }
                            ]
                        }
                    ],
                    "object": "instagram"
                })
            actual = response.json()
            print(f"Actual response for instagram is {actual}")
            assert actual == 'success'
            assert _wait_for_metric(user['account'], MetricType.prod_chat, "instagram") > 0


def test_chat_verification():
    response = client.get(
        f"/api/bot/{bot}/verify/chat",
        headers={"Authorization": token_type + " " + token},
        timeout=0,
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"]


def test_chat_with_user():
    access_token = chat_client_config["config"]["headers"]["authorization"][
        "access_token"
    ]
    token_type = chat_client_config["config"]["headers"]["authorization"]["token_type"]
    response = client.post(
        f"/api/bot/{bot}/chat",
        json={"data": "Hi"},
        headers={"Authorization": token_type + " " + token},
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"]
    assert Utility.check_empty_string(actual["message"])

    response = client.post(
        f"/api/bot/{bot}/chat",
        json={"data": "Hi"},
        headers={"Authorization": f"{token_type} {access_token}"},
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"]
    assert Utility.check_empty_string(actual["message"])
    assert (
            MeteringProcessor.get_metric_count(
                bot_account, metric_type=MetricType.test_chat, channel_type="chat_client"
            )
            >= 2
    )


def test_chat_empty_data():
    response = client.post(
        f"/api/bot/{bot}/chat",
        json={"data": ""},
        headers={"Authorization": token_type + " " + token},
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] == 422
    assert actual["data"] is None
    assert actual["message"] == [
        {"loc": ["body", "data"], "msg": "data cannot be empty!", "type": "value_error"}
    ]


def test_chat_with_data_not_present():
    response = client.post(
        f"/api/bot/{bot}/chat",
        json={"name": "nupur"},
        headers={"Authorization": token_type + " " + token},
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] == 422
    assert actual["data"] is None
    print(actual["message"])
    assert actual["message"] == [
        {
            "loc": ["body", "data"],
            "msg": "field required",
            "type": "value_error.missing",
        }
    ]


def test_chat_invalid_json():
    response = client.post(
        f"/api/bot/{bot}/chat",
        headers={"Authorization": token_type + " " + token},
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] == 422
    assert actual["data"] is None
    assert actual["message"] == [
        {"loc": ["body"], "msg": "field required", "type": "value_error.missing"}
    ]


def test_chat_string_with_blank_spaces():
    response = client.post(
        f"/api/bot/{bot}/chat",
        json={"data": "  "},
        headers={"Authorization": token_type + " " + token},
    )
    actual = response.json()
    data = MeteringProcessor.get_logs(
        bot_account, metric_type=MetricType.test_chat, bot=bot
    )
    assert data
    assert not actual["success"]
    assert actual["error_code"] == 422
    assert actual["data"] is None
    assert actual["message"] == [
        {"loc": ["body", "data"], "msg": "data cannot be empty!", "type": "value_error"}
    ]


def test_chat_with_user_with_metadata():
    with patch.object(
            KaironMessageProcessor, "handle_message"
    ) as mocked_handle_message:
        mocked_handle_message.return_value = {
            "nlu": "intent_prediction",
            "action": "action_prediction",
            "response": "response_data",
            "slots": "slot_data",
            "events": "event_data",
        }

        request_body = {
            "data": "Hi",
            "metadata": {"name": "test_chat", "tabname": "coaching"},
        }

        response = client.post(
            f"/api/bot/{bot}/chat",
            json=request_body,
            headers={"Authorization": token_type + " " + token},
        )
        actual = response.json()
        assert actual["success"]
        assert actual["error_code"] == 0
        metadata = mocked_handle_message.call_args
        assert metadata.args[0].metadata["name"] == "test_chat"
        assert metadata.args[0].metadata["tabname"] == "coaching"


def test_chat_with_user_with_invalid_metadata():
    request_body = {"data": "Hi", "metadata": 20}

    response = client.post(
        f"/api/bot/{bot}/chat",
        json=request_body,
        headers={"Authorization": token_type + " " + token},
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] == 422
    assert actual["message"] == [
        {
            "loc": ["body", "metadata"],
            "msg": "value is not a valid dict",
            "type": "type_error.dict",
        }
    ]
    assert actual["data"] is None


def test_chat_fetch_from_cache():
    response = client.post(
        f"/api/bot/{bot}/chat",
        json={"data": "Hi"},
        headers={"Authorization": token_type + " " + token},
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"]
    assert Utility.check_empty_string(actual["message"])


def test_chat_model_not_trained():
    response = client.post(
        f"/api/bot/{bot3}/chat",
        json={"data": "Hi"},
        headers={"Authorization": f"{token_type} {token}"},
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] == 422
    assert actual["data"] is None
    assert actual["message"] == "Bot has not been trained yet!"


def test_chat_with_different_bot_not_allowed():
    response = client.post(
        f"/api/bot/test/chat",
        json={"data": "Hi"},
        headers={"Authorization": token_type + " " + token},
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] == 422
    assert actual["data"] is None
    assert actual["message"] == "Access to bot is denied"


def test_chat_with_different_bot_using_token_for_different_bot():
    access_token, _ = Authentication.generate_integration_token(
        bot, "test@chat.com", name="integration_token_for_chat_service"
    )
    response = client.post(
        f"/api/bot/{bot2}/chat",
        json={"data": "Hi"},
        headers={"Authorization": token_type + " " + access_token},
        timeout=0,
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] == 401
    assert not actual["data"]
    assert actual["message"] == "Access to bot is denied"


def test_chat_with_bot_using_deleted_token():
    access_token, _ = Authentication.generate_integration_token(
        bot, "test@chat.com", name="integration_token_1"
    )
    Authentication.update_integration_token(
        "integration_token_1", bot, "test@chat.com", INTEGRATION_STATUS.DELETED.value
    )
    response = client.post(
        f"/api/bot/{bot}/chat",
        json={"data": "Hi"},
        headers={"Authorization": token_type + " " + access_token},
        timeout=0,
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] == 401
    assert not actual["data"]
    assert actual["message"] == "Access to bot is denied"


def test_chat_different_bot():
    response = client.post(
        f"/api/bot/{bot2}/chat",
        json={"data": "Hi"},
        headers={"Authorization": token_type + " " + token},
        timeout=0,
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"]
    assert Utility.check_empty_string(actual["message"])


def test_chat_with_limited_access():
    action_response = {
        "events": [
            {
                "event": "slot",
                "timestamp": None,
                "name": "kairon_action_response",
                "value": "Michael",
            }
        ],
        "responses": [
            {
                "text": "Welcome to kairon",
                "buttons": [],
                "elements": [],
                "custom": {},
                "template": None,
                "response": None,
                "image": None,
                "attachment": None,
            }
        ],
    }

    access_token, _ = Authentication.generate_integration_token(
        bot2,
        "test@chat.com",
        expiry=5,
        access_limit=["/api/bot/.+/chat"],
        name="integration token",
    )
    response = client.post(
        f"/api/bot/{bot2}/chat",
        json={"data": "Hi"},
        headers={
            "Authorization": f"{token_type} {access_token}",
            "X-USER": "testUser",
        },
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"]
    assert actual["data"]["response"] == [
        {
            "recipient_id": "testUser",
            "text": "Sorry I didn't get that. Can you rephrase?",
        }
    ]
    data = MeteringProcessor.get_logs(
        bot_account, metric_type=MetricType.prod_chat, bot=bot2
    )
    assert len(data["logs"]) > 0
    assert len(data["logs"]) == data["total"]
    assert (
            MeteringProcessor.get_metric_count(
                bot_account, metric_type=MetricType.prod_chat, channel_type="chat_client"
            )
            > 0
    )

    response = client.post(
        f"/api/bot/{bot2}/chat",
        json={"data": "Hi"},
        headers={"Authorization": f"{token_type} {access_token}"},
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] == 422
    assert not actual["data"]
    assert actual["message"] == "Alias user missing for integration"


def test_chat_with_limited_access_without_integration():
    action_response = {
        "events": [
            {
                "event": "slot",
                "timestamp": None,
                "name": "kairon_action_response",
                "value": "Michael",
            }
        ],
        "responses": [
            {
                "text": None,
                "buttons": [],
                "elements": [],
                "custom": {},
                "template": None,
                "response": "utter_greet",
                "image": None,
                "attachment": None,
            }
        ],
    }

    access_token = Authentication.create_access_token(
        data={"sub": "test@chat.com", "access-limit": ["/api/bot/.+/chat"]},
    )
    response = client.post(
        f"/api/bot/{bot2}/chat",
        json={"data": "Hi"},
        headers={
            "Authorization": f"{token_type} {access_token}",
            "X-USER": "testUser",
        },
    )
    actual = response.json()
    assert actual["data"]["response"][0]


def test_chat_limited_access_prevent_chat():
    access_token = Authentication.create_access_token(
        data={"sub": "test@chat.com", "access-limit": ["/api/bot/.+/intent"]},
        token_type=TOKEN_TYPE.INTEGRATION.value,
    )
    response = client.post(
        f"/api/bot/{bot}/chat",
        json={"data": "Hi"},
        headers={"Authorization": f"{token_type} {access_token}", "X-USER": "testUser"},
    )
    actual = response.json()
    assert actual["message"] == "Access denied for this endpoint"


def test_reload():
    response = client.get(
        f"/api/bot/{bot}/reload",
        headers={"Authorization": token_type + " " + token},
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"] is None
    assert actual["message"] == "Reloading Model!"
    actual_headers = [
        (k.lower(), v)
        for k, v in response.headers.items()
        if k.lower() != "content-length"
    ]
    print(actual_headers)
    expected_headers = [
        ("content-type", "application/json"),
        ("server", "Secure"),
        ("strict-transport-security", "includeSubDomains; preload; max-age=31536000"),
        ("x-frame-options", "SAMEORIGIN"),
        ("x-content-type-options", "nosniff"),
        (
            "content-security-policy",
            "default-src 'self'; frame-ancestors 'self'; form-action 'self'; base-uri 'self'; connect-src 'self'; frame-src 'self'; style-src 'self' https: 'unsafe-inline'; img-src 'self' https:; script-src 'self' https: 'unsafe-inline'",
        ),
        ("referrer-policy", "no-referrer"),
        ("cache-control", "must-revalidate"),
        (
            "permissions-policy",
            "accelerometer=(), autoplay=(), camera=(), document-domain=(), encrypted-media=(), fullscreen=(), vibrate=(), geolocation=(), gyroscope=(), magnetometer=(), microphone=(), midi=(), payment=(), picture-in-picture=(), sync-xhr=(), usb=()",
        ),
        ("cross-origin-embedder-policy", "require-corp"),
        ("cross-origin-opener-policy", "same-origin"),
        ("cross-origin-resource-policy", "same-origin"),
    ]
    for header in expected_headers:
        assert header in actual_headers


@patch("kairon.chat.utils.ChatUtils.reload")
def test_reload_logging(mock_reload):
    processor = MongoProcessor()
    start_time = datetime.utcnow() - timedelta(days=1)
    end_time = datetime.utcnow() + timedelta(days=1)
    mock_reload.return_value = None
    response = client.get(
        f"/api/bot/{bot}/reload",
        headers={"Authorization": token_type + " " + token},
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"] is None
    assert actual["message"] == "Reloading Model!"
    logs = processor.get_logs(bot, "audit_logs", start_time, end_time)
    logs[0].pop("timestamp")
    logs[0].pop("_id")
    logs[0]["data"].pop("process_id")
    assert logs[0] == {
        "attributes": [{"key": "bot", "value": bot}],
        "user": "test@chat.com",
        "action": "activity",
        "entity": "model_reload",
        "data": {
            "message": None,
            "username": "test@chat.com",
            "exception": None,
            "status": "Success",
        },
    }


@mock.patch("kairon.chat.agent_processor.AgentProcessor.reload", autospec=True)
def test_reload_event_exception(mock_reload):
    processor = MongoProcessor()
    start_time = datetime.utcnow() - timedelta(days=1)
    end_time = datetime.utcnow() + timedelta(days=1)

    def _reload(*args):
        raise Exception("Simulated exception during model reload")

    mock_reload.side_effect = _reload
    response = client.get(
        f"/api/bot/{bot}/reload",
        headers={"Authorization": token_type + " " + token},
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"] is None
    assert actual["message"] == "Reloading Model!"
    logs = processor.get_logs(bot, "audit_logs", start_time, end_time)
    logs[0].pop("timestamp")
    logs[0].pop("_id")
    logs[0]["data"].pop("process_id")
    assert logs[0] == {
        "attributes": [{"key": "bot", "value": bot}],
        "user": "test@chat.com",
        "action": "activity",
        "entity": "model_reload",
        "data": {
            "message": None,
            "username": "test@chat.com",
            "exception": "Simulated exception during model reload",
            "status": "Failed",
        },
    }


def test_reload_exception():
    response = client.get(
        f"/api/bot/{bot}/reload",
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] == 401
    assert actual["data"] is None
    assert actual["message"] == "Not authenticated"


@patch(
    "kairon.chat.handlers.channels.slack.SlackHandler.is_request_from_slack_authentic"
)
def test_slack_auth_bot_challenge(mock_slack):
    headers = {
        "User-Agent": "Slackbot 1.0 (+https://api.slack.com/robots)",
        "Content-Length": "826",
        "Accept": "*/*",
        "Accept-Encoding": "gzip,deflate",
        "Cache-Control": "max-age=259200",
        "Content-Type": "application/json",
        "X-Forwarded-For": "3.237.67.113",
        "X-Forwarded-Proto": "http",
        "X-Slack-Request-Timestamp": "1644676934",
        "X-Slack-Retry-Reason": "http_error",
        "X-Slack-Signature": "v0=65e62a2a81ebac3825a7aeec1f7033977e31f6ccff988ec11aaf06884553834a",
    }
    patch.dict(Utility.environment["action"], {"url": None})
    response = client.post(
        f"/api/bot/slack/{bot}/{token}",
        headers=headers,
        json={
            "token": "RrNd3SaNJNaP28TTauAYCmJw",
            "challenge": "sjYDB2ccaT5wpcGyawz6BTDbiujZCBiVwSQR87t3Q3yqgoHFkkTy",
            "type": "url_verification",
        },
    )
    actual = response.json()
    assert actual == "sjYDB2ccaT5wpcGyawz6BTDbiujZCBiVwSQR87t3Q3yqgoHFkkTy"


@patch("slack_sdk.web.client.WebClient.team_info")
@patch("slack_sdk.web.client.WebClient.oauth_v2_access")
def test_slack_install_app_using_oauth(mock_slack_oauth, mock_slack_team_info_):
    mock_slack_team_info_.return_value = SlackResponse(
        client=client,
        http_verb="POST",
        api_url="https://slack.com/api/team.info",
        req_args={},
        data={
            "ok": True,
            "team": {
                "id": "T03BNQE7HLZ",
                "name": "airbus",
                "avatar_base_url": "https://ca.slack-edge.com/",
                "is_verified": False,
            },
        },
        headers=dict(),
        status_code=200,
    ).validate()
    mock_slack_oauth.return_value = SlackResponse(
        client=client,
        http_verb="POST",
        api_url="https://slack.com/api/team.info",
        req_args={},
        data={
            "ok": True,
            "access_token": "xoxb-987654321098-801939352912-v3zq6MYNu62oSs8vammWOY8K",
            "team": {
                "id": "T03BNQE7HLZ",
                "name": "airbus",
                "avatar_base_url": "https://ca.slack-edge.com/",
                "is_verified": False,
            },
        },
        headers=dict(),
        status_code=200,
    ).validate()
    encoded_url_ = urlencode(
        {"code": "98765432109765432asdfghjkl", "state": ""}, quote_via=quote_plus
    )
    response = client.get(
        f"/api/bot/slack/{bot}/{token}?{encoded_url_}", allow_redirects=False
    )
    assert "https://app.slack.com/client/T03BNQE7HLZ" == response.headers["location"]
    assert response.status_code == 303


def test_slack_invalid_auth():
    headers = {
        "User-Agent": "Slackbot 1.0 (+https://api.slack.com/robots)",
        "Content-Length": "826",
        "Accept": "*/*",
        "Accept-Encoding": "gzip,deflate",
        "Cache-Control": "max-age=259200",
        "Content-Type": "application/json",
        "X-Forwarded-For": "3.237.67.113",
        "X-Forwarded-Proto": "http",
        "X-Slack-Request-Timestamp": "1644676934",
        "X-Slack-Retry-Num": "1",
        "X-Slack-Retry-Reason": "http_error",
        "X-Slack-Signature": "v0=65e62a2a81ebac3825a7aeec1f7033977e31f6ccff988ec11aaf06884553834a",
    }
    patch.dict(Utility.environment["action"], {"url": None})
    response = client.post(
        f"/api/bot/slack/{bot}/123",
        headers=headers,
        json={
            "token": "RrNd3SaNJNaP28TTauAYCmJw",
            "team_id": "TPKTMACSU",
            "api_app_id": "APKTXRPMK",
            "event": {
                "client_msg_id": "77eafc15-4e7a-46d1-b03f-bf953fa801dc",
                "type": "message",
                "text": "Hi",
                "user": "UPKTMK5BJ",
                "ts": "1644670603.521219",
                "team": "TPKTMACSU",
                "blocks": [
                    {
                        "type": "rich_text",
                        "block_id": "ssu6",
                        "elements": [
                            {
                                "type": "rich_text_section",
                                "elements": [{"type": "text", "text": "Hi"}],
                            }
                        ],
                    }
                ],
                "channel": "DPKTY81UM",
                "event_ts": "1644670603.521219",
                "channel_type": "im",
            },
            "type": "event_callback",
            "event_id": "Ev032U6W5N1G",
            "event_time": 1644670603,
            "authed_users": ["UPKE20JE8"],
            "authorizations": [
                {
                    "enterprise_id": None,
                    "team_id": "TPKTMACSU",
                    "user_id": "UPKE20JE8",
                    "is_bot": True,
                    "is_enterprise_install": False,
                }
            ],
            "is_ext_shared_channel": False,
            "event_context": "4-eyJldCI6Im1lc3NhZ2UiLCJ0aWQiOiJUUEtUTUFDU1UiLCJhaWQiOiJBUEtUWFJQTUsiLCJjaWQiOiJEUEtUWTgxVU0ifQ",
        },
    )
    actual = response.json()
    assert actual["error_code"] == 401
    assert actual == {
        "data": None,
        "success": False,
        "error_code": 401,
        "message": "Could not validate credentials",
    }


@patch("kairon.chat.handlers.channels.telegram.TelegramOutput")
def test_telegram_auth_failed_telegram_verify(mock_telegram_out):
    mock_telegram_out.get_me.return_value = "test"
    response = client.post(
        f"/api/bot/telegram/{bot}/{token}",
        json={
            "update_id": 483117514,
            "message": {
                "message_id": 14,
                "from": {
                    "id": 1422280657,
                    "is_bot": False,
                    "first_name": "Fahad Ali",
                    "language_code": "en",
                },
                "chat": {
                    "id": 1422280657,
                    "first_name": "Fahad Ali",
                    "type": "private",
                },
                "date": 1645433258,
                "text": "hi",
            },
        },
    )
    actual = response.json()
    assert actual == "failed"


def test_hangout_invalid_auth():
    patch.dict(Utility.environment["action"], {"url": None})
    response = client.post(
        f"/api/bot/hangouts/{bot}/123",
        json={
            "type": "MESSAGE",
            "message": {"sender": {"displayName": "Test"}, "text": "Hello!"},
            "space": {"type": "ROOM"},
        },
    )
    actual = response.json()
    assert actual == {
        "data": None,
        "success": False,
        "error_code": 401,
        "message": "Could not validate credentials",
    }


@patch("kairon.chat.handlers.channels.hangouts.id_token.verify_token")
def test_hangout_auth_failed_hangout_verify(mock_verify_token):
    mock_verify_token.side_effect = ValueError("test")
    with pytest.raises(Exception):
        response = client.post(
            f"/api/bot/hangouts/{bot}/{token}",
            headers={"Authorization": "Bearer Test"},
            json={
                "type": "MESSAGE",
                "message": {"sender": {"displayName": "Test"}, "text": "Hello!"},
                "space": {"type": "ROOM"},
            },
        )
        actual = response.json()
        assert actual["error_code"] == 401


@patch("kairon.chat.handlers.channels.hangouts.id_token.verify_token")
def test_hangout_auth_hangout_verify(mock_verify_token):
    mock_verify_token.return_value = {"iss": "chat@system.gserviceaccount.com"}
    response = client.post(
        f"/api/bot/hangouts/{bot}/{token}",
        headers={"Authorization": "Bearer Test"},
        json={
            "type": "MESSAGE",
            "message": {"sender": {"displayName": "Test"}, "text": None},
            "space": {"type": "ROOM", "displayName": "bot"},
        },
    )
    actual = response.json()
    assert actual == {"status": "OK"}

    response = client.get(
        f"/api/bot/hangouts/{bot}/{token}", headers={"Authorization": "Bearer Test"}
    )
    actual = response.json()
    assert actual == {"status": "ok"}


def test_messenger_invalid_auth():
    response = client.post(
        f"/api/bot/messenger/{bot}/123",
        headers={"X-Hub-Signature": "invalid"},
        json={
            "object": "page",
            "entry": [
                {
                    "id": "104610528288640",
                    "time": 1646648478575,
                    "messaging": [
                        {
                            "sender": {"id": "4237571439620831"},
                            "recipient": {"id": "104610528288640"},
                            "timestamp": 1646647205156,
                            "message": {
                                "mid": "m_J-gcviaJSGp427f7jzL2PBygi_iiuvCXf2eCu2qb-kr9onZGEYfSoC7TctL84humv0mbtH7GsQ0vmELAGS74Ew",
                                "text": "hi",
                                "nlp": {
                                    "intents": [],
                                    "entities": {
                                        "wit$location:location": [
                                            {
                                                "id": "624173841772436",
                                                "name": "wit$location",
                                                "role": "location",
                                                "start": 0,
                                                "end": 2,
                                                "body": "hi",
                                                "confidence": 0.3146,
                                                "entities": [],
                                                "suggested": True,
                                                "value": "hi",
                                                "type": "value",
                                            }
                                        ]
                                    },
                                    "traits": {
                                        "wit$sentiment": [
                                            {
                                                "id": "5ac2b50a-44e4-466e-9d49-bad6bd40092c",
                                                "value": "positive",
                                                "confidence": 0.7336,
                                            }
                                        ],
                                        "wit$greetings": [
                                            {
                                                "id": "5900cc2d-41b7-45b2-b21f-b950d3ae3c5c",
                                                "value": "true",
                                                "confidence": 0.9999,
                                            }
                                        ],
                                    },
                                    "detected_locales": [
                                        {"locale": "mr_IN", "confidence": 0.7365}
                                    ],
                                },
                            },
                        }
                    ],
                }
            ],
        },
    )
    actual = response.json()
    assert actual == {
        "data": None,
        "success": False,
        "error_code": 401,
        "message": "Could not validate credentials",
    }


def test_instagram_invalid_auth():
    patch.dict(Utility.environment["action"], {"url": None})
    response = client.post(
        f"/api/bot/instagram/{bot}/123",
        headers={"X-Hub-Signature": "invalid"},
        json={
            "object": "page",
            "entry": [
                {
                    "id": "104610528288640",
                    "time": 1646648478575,
                    "messaging": [
                        {
                            "sender": {"id": "4237571439620831"},
                            "recipient": {"id": "104610528288640"},
                            "timestamp": 1646647205156,
                            "message": {
                                "mid": "m_J-gcviaJSGp427f7jzL2PBygi_iiuvCXf2eCu2qb-kr9onZGEYfSoC7TctL84humv0mbtH7GsQ0vmELAGS74Ew",
                                "text": "hi",
                                "nlp": {
                                    "intents": [],
                                    "entities": {
                                        "wit$location:location": [
                                            {
                                                "id": "624173841772436",
                                                "name": "wit$location",
                                                "role": "location",
                                                "start": 0,
                                                "end": 2,
                                                "body": "hi",
                                                "confidence": 0.3146,
                                                "entities": [],
                                                "suggested": True,
                                                "value": "hi",
                                                "type": "value",
                                            }
                                        ]
                                    },
                                    "traits": {
                                        "wit$sentiment": [
                                            {
                                                "id": "5ac2b50a-44e4-466e-9d49-bad6bd40092c",
                                                "value": "positive",
                                                "confidence": 0.7336,
                                            }
                                        ],
                                        "wit$greetings": [
                                            {
                                                "id": "5900cc2d-41b7-45b2-b21f-b950d3ae3c5c",
                                                "value": "true",
                                                "confidence": 0.9999,
                                            }
                                        ],
                                    },
                                    "detected_locales": [
                                        {"locale": "mr_IN", "confidence": 0.7365}
                                    ],
                                },
                            },
                        }
                    ],
                }
            ],
        },
    )
    actual = response.json()
    assert actual == {
        "data": None,
        "success": False,
        "error_code": 401,
        "message": "Could not validate credentials",
    }


def test_whatsapp_invalid_token():
    response = client.post(
        f"/api/bot/whatsapp/{bot}/123",
        headers={"hub.verify_token": "invalid", "hub.challenge": "return test"},
    )
    actual = response.json()
    assert actual == {
        "data": None,
        "success": False,
        "error_code": 401,
        "message": "Could not validate credentials",
    }


def test_whatsapp_channel_not_configured():
    access_token, _ = Authentication.generate_integration_token(
        bot3,
        "test@chat.com",
        expiry=5,
        access_limit=["/api/bot/whatsapp/.+/.+"],
        name="whatsapp integration",
    )

    response = client.post(
        f"/api/bot/whatsapp/{bot3}/{access_token}",
        headers={"hub.verify_token": "valid", "X-USER": "udit"},
        json={
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "WHATSAPP_BUSINESS_ACCOUNT_ID",
                    "changes": [
                        {
                            "value": {
                                "messaging_product": "whatsapp",
                                "metadata": {
                                    "display_phone_number": "910123456789",
                                    "phone_number_id": "12345678",
                                },
                                "contacts": [
                                    {
                                        "profile": {"name": "udit"},
                                        "wa_id": "wa-123456789",
                                    }
                                ],
                                "messages": [
                                    {
                                        "from": "910123456789",
                                        "id": "wappmsg.ID",
                                        "timestamp": "21-09-2022 12:05:00",
                                        "text": {"body": "hi"},
                                        "type": "text",
                                    }
                                ],
                            },
                            "field": "messages",
                        }
                    ],
                }
            ],
        },
    )
    actual = response.json()
    assert actual == {
        "success": False,
        "message": "Channels matching query does not exist.",
        "data": None,
        "error_code": 422,
    }


def test_whatsapp_invalid_hub_signature():
    def _mock_validate_hub_signature(*args, **kwargs):
        return False

    with patch.object(
            MessengerHandler, "validate_hub_signature", _mock_validate_hub_signature
    ):
        response = client.post(
            f"/api/bot/whatsapp/{bot}/{token}",
            headers={"hub.verify_token": "valid"},
            json={
                "object": "whatsapp_business_account",
                "entry": [
                    {
                        "id": "WHATSAPP_BUSINESS_ACCOUNT_ID",
                        "changes": [
                            {
                                "value": {
                                    "messaging_product": "whatsapp",
                                    "metadata": {
                                        "display_phone_number": "910123456789",
                                        "phone_number_id": "12345678",
                                    },
                                    "contacts": [
                                        {
                                            "profile": {"name": "udit"},
                                            "wa_id": "wa-123456789",
                                        }
                                    ],
                                    "messages": [
                                        {
                                            "from": "910123456789",
                                            "id": "wamid.ID",
                                            "timestamp": "21-09-2022 12:05:00",
                                            "text": {"body": "hi"},
                                            "type": "text",
                                        }
                                    ],
                                },
                                "field": "messages",
                            }
                        ],
                    }
                ],
            },
        )
    actual = response.json()
    assert actual == "not validated"


@pytest.mark.asyncio
async def _mock_check_live_agent_active(*args, **kwargs):
    return False


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_valid_text_message_request(mock_validate, mock_actor):
    responses.add("POST", "https://graph.facebook.com/v19.0/12345678/messages", json={})
    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WHATSAPP_BUSINESS_ACCOUNT_ID",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "910123456789",
                                "phone_number_id": "12345678",
                            },
                            "contacts": [
                                {
                                    "profile": {"name": "udit"},
                                    "wa_id": "wa-123456789",
                                }
                            ],
                            "messages": [
                                {
                                    "from": "910123456789",
                                    "id": "wappmsg.ID",
                                    "timestamp": "21-09-2022 12:05:00",
                                    "text": {"body": "hi"},
                                    "type": "text",
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )

    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
@mock.patch(
    "kairon.chat.handlers.channels.whatsapp.Whatsapp.process_message", autospec=True
)
def test_whatsapp_exception_when_try_to_handle_webhook_for_whatsapp_message(
        mock_process_message, mock_validate, mock_actor
):
    responses.add("POST", "https://graph.facebook.com/v19.0/12345678/messages", json={})
    mock_process_message.side_effect = Exception
    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WHATSAPP_BUSINESS_ACCOUNT_ID",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "910123456789",
                                "phone_number_id": "12345678",
                            },
                            "contacts": [
                                {
                                    "profile": {"name": "udit"},
                                    "wa_id": "wa-123456789",
                                }
                            ],
                            "messages": [
                                {
                                    "from": "910123456789",
                                    "id": "wappmsg.ID",
                                    "timestamp": "21-09-2022 12:05:00",
                                    "text": {"body": "hi"},
                                    "type": "text",
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )

    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_valid_button_message_request(mock_validate, mock_actor):
    responses.add("POST", "https://graph.facebook.com/v19.0/12345678/messages", json={})
    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WHATSAPP_BUSINESS_ACCOUNT_ID",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "910123456789",
                                "phone_number_id": "12345678",
                            },
                            "contacts": [
                                {
                                    "profile": {"name": "udit"},
                                    "wa_id": "wa-123456789",
                                }
                            ],
                            "messages": [
                                {
                                    "from": "910123456789",
                                    "id": "wappmsg.ID",
                                    "timestamp": "21-09-2022 12:05:00",
                                    "button": {
                                        "text": "buy now",
                                        "payload": "buy kairon for 1 billion",
                                    },
                                    "type": "button",
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )

    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_valid_button_message_request_without_payload_value(mock_validate, mock_actor):
    responses.add("POST", "https://graph.facebook.com/v19.0/12345678/messages", json={})
    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WHATSAPP_BUSINESS_ACCOUNT_ID",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "910123456789",
                                "phone_number_id": "12345678",
                            },
                            "contacts": [
                                {
                                    "profile": {"name": "udit"},
                                    "wa_id": "wa-123456789",
                                }
                            ],
                            "messages": [
                                {
                                    "context": {
                                        "from": "910123456789",
                                        "id": "wamid.HBgMOTE4MDk1MTAzMDIyFQIAERgSMDA3RkQTQxN0RBMDZEAA=="
                                    },
                                    "from": "910123456789",
                                    "id": "wappmsg.ID",
                                    "timestamp": "21-09-2022 12:05:00",
                                    "button": {
                                        "text": "buy now",
                                        "payload": "buy now",
                                    },
                                    "type": "button",
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )

    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_valid_button_message_request_without_payload_key(mock_validate, mock_actor):
    responses.add("POST", "https://graph.facebook.com/v19.0/12345678/messages", json={})
    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WHATSAPP_BUSINESS_ACCOUNT_ID",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "910123456789",
                                "phone_number_id": "12345678",
                            },
                            "contacts": [
                                {
                                    "profile": {"name": "udit"},
                                    "wa_id": "wa-123456789",
                                }
                            ],
                            "messages": [
                                {
                                    "context": {
                                        "from": "910123456789",
                                        "id": "wamid.HBgMOTE4MDk1MTAzMDIyFQIAERgSMDA3RkQTQxN0RBMDZEAA=="
                                    },
                                    "from": "910123456789",
                                    "id": "wappmsg.ID",
                                    "timestamp": "21-09-2022 12:05:00",
                                    "button": {
                                        "text": "buy now",
                                    },
                                    "type": "button",
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )
    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_valid_attachment_message_request(mock_validate, mock_actor):
    responses.add("POST", "https://graph.facebook.com/v19.0/12345678/messages", json={})
    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor
    payload = {
                    "object": "whatsapp_business_account",
                    "entry": [
                        {
                            "id": "WHATSAPP_BUSINESS_ACCOUNT_ID",
                            "changes": [
                                {
                                    "value": {
                                        "messaging_product": "whatsapp",
                                        "metadata": {
                                            "display_phone_number": "910123456789",
                                            "phone_number_id": "12345678",
                                        },
                                        "contacts": [
                                            {
                                                "profile": {"name": "udit"},
                                                "wa_id": "wa-123456789",
                                            }
                                        ],
                                        "messages": [
                                            {
                                                "from": "910123456789",
                                                "id": "wappmsg.ID",
                                                "timestamp": "21-09-2022 12:05:00",
                                                "document": {"id": "sdfghj567"},
                                                "type": "document",
                                            }
                                        ],
                                    },
                                    "field": "messages",
                                }
                            ],
                        }
                    ],
                }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )
    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_payment_message_request(mock_validate, mock_actor):
    responses.add("POST", "https://graph.facebook.com/v19.0/12345678/messages", json={})
    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor
    payload = {
                    "object": "whatsapp_business_account",
                    "entry": [
                        {
                            "id": "190133580861200",
                            "changes": [
                                {
                                    "value": {
                                        "messaging_product": "whatsapp",
                                        "metadata": {
                                            "display_phone_number": "918657459321",
                                            "phone_number_id": "257191390803220",
                                        },
                                        "statuses": [
                                            {
                                                "id": "wamid.HBgMOTE5NTR1OTkxNjg1FQIAEhgKNDBzOTkxOTI5NgA=",
                                                "status": "captured",
                                                "timestamp": "1724764153",
                                                "recipient_id": "919515991234",
                                                "type": "payment",
                                                "payment": {
                                                    "reference_id": "BM3-43D-12",
                                                    "amount": {"value": 100, "offset": 100},
                                                    "currency": "INR",
                                                    "transaction": {
                                                        "id": "order_Ovpn6PVVFYbmK3",
                                                        "type": "razorpay",
                                                        "status": "success",
                                                        "created_timestamp": 1724764153,
                                                        "updated_timestamp": 1724764153,
                                                        "amount": {"value": 100, "offset": 100},
                                                        "currency": "INR",
                                                        "method": {"type": "upi"},
                                                    },
                                                    "receipt": "receipt-value",
                                                    "notes": {"key1": "value1", "key2": "value2"},
                                                },
                                            }
                                        ],
                                    },
                                    "field": "messages",
                                }
                            ],
                        }
                    ],
                }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )
    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_valid_order_message_request(mock_validate, mock_actor):
    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor

    request_json = {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "108103872212677",
                    "changes": [
                        {
                            "value": {
                                "messaging_product": "whatsapp",
                                "metadata": {
                                    "display_phone_number": "919876543210",
                                    "phone_number_id": "108578266683441",
                                },
                                "contacts": [
                                    {
                                        "profile": {"name": "Hitesh"},
                                        "wa_id": "919876543210",
                                    }
                                ],
                                "messages": [
                                    {
                                        "from": "919876543210",
                                        "id": "wamid.HBgMOTE5NjU3DMU1MDIyQFIAEhggNzg5MEYwNEIyNDA1Q0IxMzU2QkI0NDc3RTVGMzYxNUEA",
                                        "timestamp": "1691598412",
                                        "type": "order",
                                        "order": {
                                            "catalog_id": "538971028364699",
                                            "product_items": [
                                                {
                                                    "product_retailer_id": "akuba13e44",
                                                    "quantity": 1,
                                                    "item_price": 200,
                                                    "currency": "INR",
                                                },
                                                {
                                                    "product_retailer_id": "0z10aj0bmq",
                                                    "quantity": 1,
                                                    "item_price": 600,
                                                    "currency": "INR",
                                                },
                                            ],
                                        },
                                    }
                                ],
                            },
                            "field": "messages",
                        }
                    ],
                }
            ],
        }

    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=request_json,
    )
    actual = response.json()
    assert actual == "success"
    args, kwargs = executor.execute.call_args
    assert len(executor.execute.call_args[0]) == 4
    assert args[3] == bot
    assert not DeepDiff(args[1], request_json)
    assert not DeepDiff(args[2], {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp', 'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(int, bson.int64.Int64)])


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_valid_flows_message_request(mock_validate, mock_actor):
    responses.add("POST", "https://graph.facebook.com/v19.0/12345678/messages", json={})
    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "147142368486217",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "918657011111",
                                "phone_number_id": "142427035629239",
                            },
                            "contacts": [
                                {
                                    "profile": {"name": "Mahesh"},
                                    "wa_id": "919515991111",
                                }
                            ],
                            "messages": [
                                {
                                    "context": {
                                        "from": "918657011111",
                                        "id": "wamid.HBgMOTE5NTE1OTkxNjg1FQIAERgSMjVGRjYwODI3RkMyOEQ0NUM1AA==",
                                    },
                                    "from": "919515991111",
                                    "id": "wamid.HBgMOTE5NTE1OTkxNjg1FQIAEhggQTRBQUYyODNBQkMwNEIzRDQ0MUI1ODkyMTE2NTMA",
                                    "timestamp": "1703257297",
                                    "type": "interactive",
                                    "interactive": {
                                        "type": "nfm_reply",
                                        "nfm_reply": {
                                            "response_json": '{"flow_token":"AQBBBBBCS5FpgQ_cAAAAAD0QI3s.","firstName":"Mahesh ","lastName":"Sattala ","pincode":"523456","district":"Bangalore ","houseNumber":"5-6","dateOfBirth":"1703257240046","source":"SOCIAL_MEDIA","landmark":"HSR Layout ","email":"maheshsattala@gmail.com"}',
                                            "body": "Sent",
                                            "name": "flow",
                                        },
                                    },
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )
    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_valid_location_message_request(mock_validate, mock_actor):
    responses.add("POST", "https://graph.facebook.com/v19.0/12345678/messages", json={})
    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "102290129340398",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "15550783881",
                                "phone_number_id": "106540352242922"
                            },
                            "contacts": [
                                {
                                    "profile": {
                                        "name": "Pablo Morales"
                                    },
                                    "wa_id": "16505551234"
                                }
                            ],
                            "messages": [
                                {
                                    "context": {
                                        "from": "15550783881",
                                        "id": "wamid.HBgLMTY0NjcwNDM1OTUVAgARGBI1QjJGRjI1RDY0RkE4Nzg4QzcA"
                                    },
                                    "from": "16505551234",
                                    "id": "wamid.HBgLMTY0NjcwNDM1OTUVAgASGBQzQTRCRDcwNzgzMTRDNTAwRTgwRQA=",
                                    "timestamp": "1702920965",
                                    "location": {
                                        "address": "1071 5th Ave, New York, NY 10128",
                                        "latitude": 40.782910059774,
                                        "longitude": -73.959075808525,
                                        "name": "Solomon R. Guggenheim Museum"
                                    },
                                    "type": "location"
                                }
                            ]
                        },
                        "field": "messages"
                    }
                ]
            }
        ]
    }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )
    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_invalid_message_request(mock_validate, mock_actor):
    responses.add("POST", "https://graph.facebook.com/v19.0/12345678/messages", json={})
    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "102290129340398",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "15550783881",
                                "phone_number_id": "106540352242922"
                            },
                            "contacts": [
                                {
                                    "profile": {
                                        "name": "Pablo Morales"
                                    },
                                    "wa_id": "16505551234"
                                }
                            ],
                            "messages": [
                                {
                                    "context": {
                                        "from": "15550783881",
                                        "id": "wamid.HBgLMTY0NjcwNDM1OTUVAgARGBI1QjJGRjI1RDY0RkE4Nzg4QzcA"
                                    },
                                    "from": "16505551234",
                                    "id": "wamid.HBgLMTY0NjcwNDM1OTUVAgASGBQzQTRCRDcwNzgzMTRDNTAwRTgwRQA=",
                                    "timestamp": "1702920965",
                                    "location": {
                                        "address": "1071 5th Ave, New York, NY 10128",
                                        "latitude": 40.782910059774,
                                        "longitude": -73.959075808525,
                                        "name": "Solomon R. Guggenheim Museum"
                                    },
                                    "type": "invalid"
                                }
                            ]
                        },
                        "field": "messages"
                    }
                ]
            }
        ]
    }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )
    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_valid_statuses_with_sent_request(mock_validate, mock_actor):

    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor

    payload={
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "108103872212677",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "919876543210",
                                "phone_number_id": "108578266683441",
                            },
                            "contacts": [
                                {
                                    "profile": {"name": "Hitesh"},
                                    "wa_id": "919876543210",
                                }
                            ],
                            "statuses": [
                                {
                                    "id": "wamid.HBgLMTIxMTU1NTc5NDcVAgARGBIyRkQxREUxRDJFQUJGMkQ3NDIA",
                                    "recipient_id": "91551234567",
                                    "status": "sent",
                                    "timestamp": "1691548112",
                                    "conversation": {
                                        "id": "CONVERSATION_ID",
                                        "expiration_timestamp": "1691598412",
                                        "origin": {"type": "business_initated"},
                                    },
                                    "pricing": {
                                        "pricing_model": "CBP",
                                        "billable": "True",
                                        "category": "business_initated",
                                    },
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )
    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_valid_statuses_with_delivered_request(mock_validate, mock_actor):

    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor
    payload={
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "108103872212677",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "919876543210",
                                "phone_number_id": "108578266683441",
                            },
                            "contacts": [
                                {
                                    "profile": {"name": "Hitesh"},
                                    "wa_id": "919876543210",
                                }
                            ],
                            "statuses": [
                                {
                                    "id": "wamid.HBgLMTIxMTU1NTc5NDcVAgARGBIyRkQxREUxRDJFQUJGMkQ3NDIB",
                                    "recipient_id": "91551234567",
                                    "status": "delivered",
                                    "timestamp": "1691548112",
                                    "conversation": {
                                        "id": "CONVERSATION_ID",
                                        "expiration_timestamp": "1691598412",
                                        "origin": {"type": "user_initiated"},
                                    },
                                    "pricing": {
                                        "pricing_model": "CBP",
                                        "billable": "True",
                                        "category": "service",
                                    },
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )

    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_valid_statuses_with_read_request(mock_validate, mock_actor):
    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor
    payload={
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "108103872212677",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "919876543210",
                                "phone_number_id": "108578266683441",
                            },
                            "contacts": [
                                {
                                    "profile": {"name": "Hitesh"},
                                    "wa_id": "919876543210",
                                }
                            ],
                            "statuses": [
                                {
                                    "id": "wamid.HBgLMTIxMTU1NTc5NDcVAgARGBIyRkQxREUxRDJFQUJGMkQ3NDIC",
                                    "recipient_id": "91551234567",
                                    "status": "read",
                                    "timestamp": "1691548112",
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )

    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_valid_statuses_with_errors_request(mock_validate, mock_actor):
    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor
    payload={
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "108103872212677",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "919876543219",
                                "phone_number_id": "108578266683441",
                            },
                            "contacts": [
                                {
                                    "profile": {"name": "Hitesh"},
                                    "wa_id": "919876543210",
                                }
                            ],
                            "statuses": [
                                {
                                    "id": "wamid.HBgLMTIxMTU1NTc5NDcVAgARGBIyRkQxREUxRDJFQUJGMkQ3NDIZ",
                                    "status": "failed",
                                    "timestamp": "1689380458",
                                    "recipient_id": "15551234567",
                                    "errors": [
                                        {
                                            "code": 130472,
                                            "title": "User's number is part of an experiment",
                                            "message": "User's number is part of an experiment",
                                            "error_data": {
                                                "details": "Failed to send message because this user's phone number is part of an experiment"
                                            },
                                            "href": "https://developers.facebook.com/docs/whatsapp/cloud-api/support/error-codes/",
                                        }
                                    ],
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )

    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_valid_unsupported_message_request(mock_validate, mock_actor):
    responses.add("POST", "https://graph.facebook.com/v13.0/12345678/messages", json={})

    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor
    payload={
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WHATSAPP_BUSINESS_ACCOUNT_ID",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "910123456789",
                                "phone_number_id": "12345678",
                            },
                            "contacts": [
                                {
                                    "profile": {"name": "udit"},
                                    "wa_id": "wa-123456789",
                                }
                            ],
                            "messages": [
                                {
                                    "from": "910123456789",
                                    "id": "wappmsg.ID",
                                    "timestamp": "21-09-2022 12:05:00",
                                    "text": {"body": "hi"},
                                    "type": "text",
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )

    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_bsp_valid_text_message_request(mock_validate, mock_actor):
    responses.add("POST", "https://waba-v2.360dialog.io/v1/messages", json={})
    responses.add(
        "PUT",
        "https://waba-v2.360dialog.io/v1/messages/ABEGkZZXBVAiAhAJeqFQ3Yfld16XGKKsgUYK",
        json={},
    )
    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor
    payload={
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WHATSAPP_BUSINESS_ACCOUNT_ID",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "910123456789",
                                "phone_number_id": "12345678",
                            },
                            "contacts": [
                                {
                                    "profile": {"name": "udit"},
                                    "wa_id": "wa-123456789",
                                }
                            ],
                            "messages": [
                                {
                                    "from": "910123456789",
                                    "id": "wappmsg.ID",
                                    "timestamp": "21-09-2022 12:05:00",
                                    "text": {"body": "hi"},
                                    "type": "text",
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )

    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
@patch.object(ActorFactory, "get_instance")
@patch.object(MessengerHandler, "validate_hub_signature")
def test_whatsapp_bsp_valid_button_message_request(mock_validate, mock_actor):
    responses.add("POST", "https://waba-v2.360dialog.io/v1/messages", json={})
    responses.add(
        "PUT",
        "https://waba-v2.360dialog.io/v1/messages/ABEGkZZXBVAiAhAJeqFQ3Yfld16XGKKsgUYK",
        json={},
    )
    mock_validate.return_value = True
    executor = Mock()
    mock_actor.return_value = executor
    payload={
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WHATSAPP_BUSINESS_ACCOUNT_ID",
                "changes": [
                    {
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "910123456789",
                                "phone_number_id": "12345678",
                            },
                            "contacts": [
                                {
                                    "profile": {"name": "udit"},
                                    "wa_id": "wa-123456789",
                                }
                            ],
                            "messages": [
                                {
                                    "from": "910123456789",
                                    "id": "wappmsg.ID",
                                    "timestamp": "21-09-2022 12:05:00",
                                    "button": {
                                        "text": "buy now",
                                        "payload": "buy kairon for 1 billion",
                                    },
                                    "type": "button",
                                }
                            ],
                        },
                        "field": "messages",
                    }
                ],
            }
        ],
    }
    response = client.post(
        f"/api/bot/whatsapp/{bot}/{token}",
        headers={"hub.verify_token": "valid"},
        json=payload
    )

    actual = response.json()
    assert actual == "success"
    assert not DeepDiff(executor.execute.call_args[0][1], payload, ignore_order=True)
    assert not DeepDiff(executor.execute.call_args[0][2],
                        {'is_integration_user': True, 'bot': bot, 'account': 1, 'channel_type': 'whatsapp',
                         'bsp_type': 'meta', 'tabname': 'default'}, ignore_order=True,
                        ignore_type_in_groups=[(bson.int64.Int64, int)])
    assert executor.execute.call_args[0][3] == bot


@responses.activate
def test_whatsapp_bsp_valid_attachment_message_request():
    responses.add("POST", "https://waba-v2.360dialog.io/v1/messages", json={})
    responses.add(
        "PUT",
        "https://waba-v2.360dialog.io/v1/messages/ABEGkZZXBVAiAhAJeqFQ3Yfld16XGKKsgUYK",
        json={},
    )

    response = client.post(
        f"/api/bot/whatsapp/{bot2}/{token}",
        headers={"hub.verify_token": "valid"},
        json={
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "WHATSAPP_BUSINESS_ACCOUNT_ID",
                    "changes": [
                        {
                            "value": {
                                "messaging_product": "whatsapp",
                                "metadata": {
                                    "display_phone_number": "910123456789",
                                    "phone_number_id": "12345678",
                                },
                                "contacts": [
                                    {
                                        "profile": {"name": "udit"},
                                        "wa_id": "wa-123456789",
                                    }
                                ],
                                "messages": [
                                    {
                                        "from": "910123456789",
                                        "id": "wappmsg.ID",
                                        "timestamp": "21-09-2022 12:05:00",
                                        "document": {"id": "sdfghj567"},
                                        "type": "document",
                                    }
                                ],
                            },
                            "field": "messages",
                        }
                    ],
                }
            ],
        },
    )
    actual = response.json()
    assert actual == "success"


@responses.activate
def test_whatsapp_bsp_valid_order_message_request():
    responses.add("POST", "https://waba-v2.360dialog.io/messages", json={})

    response = client.post(
        f"/api/bot/whatsapp/{bot2}/{token}",
        headers={"hub.verify_token": "valid"},
        json={
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "108103872212677",
                    "changes": [
                        {
                            "value": {
                                "messaging_product": "whatsapp",
                                "metadata": {
                                    "display_phone_number": "919876543210",
                                    "phone_number_id": "108578266683441",
                                },
                                "contacts": [
                                    {
                                        "profile": {"name": "Hitesh"},
                                        "wa_id": "919876543210",
                                    }
                                ],
                                "messages": [
                                    {
                                        "from": "919876543210",
                                        "id": "wamid.HBoMOTE5NjU3MDU1MDIyFQIAEhggNzg5MEYwNEIyNDA1Q0IxMzU4QkI0NDc3RTVGMzYxNUEA",
                                        "timestamp": "1691598412",
                                        "type": "order",
                                        "order": {
                                            "catalog_id": "538971028364699",
                                            "product_items": [
                                                {
                                                    "product_retailer_id": "akuba13e44",
                                                    "quantity": 1,
                                                    "item_price": 200,
                                                    "currency": "INR",
                                                },
                                                {
                                                    "product_retailer_id": "0z10aj0bmq",
                                                    "quantity": 1,
                                                    "item_price": 600,
                                                    "currency": "INR",
                                                },
                                            ],
                                        },
                                    }
                                ],
                            },
                            "field": "messages",
                        }
                    ],
                }
            ],
        },
    )
    actual = response.json()
    assert actual == "success"


def add_live_agent_config(bot_id, email):
    config = {
        "agent_type": "chatwoot",
        "config": {"account_id": "12", "api_access_token": "asdfghjklty67"},
        "override_bot": False,
        "trigger_on_intents": ["nlu_fallback"],
        "trigger_on_actions": ["action_default_fallback"],
    }
    responses.add(
        "GET",
        f"https://app.chatwoot.com/api/v1/accounts/{config['config']['account_id']}/inboxes",
        json={"payload": []},
    )
    responses.add(
        "POST",
        f"https://app.chatwoot.com/api/v1/accounts/{config['config']['account_id']}/inboxes",
        json={"inbox_identifier": "tSaxZWrxyFowmFHzWwhMwi5y"},
    )
    LiveAgentsProcessor.save_config(config, bot_id, email)


@responses.activate
@patch.object(SerializedTrackerAsDict, "serialise_tracker")
@patch("kairon.live_agent.chatwoot.ChatwootLiveAgent.getBusinesshours")
@patch("kairon.live_agent.chatwoot.ChatwootLiveAgent.validate_businessworkinghours")
def test_chat_with_chatwoot_agent_fallback(
        mock_validatebusinesshours, mock_getbusinesshrs, mock_tracker
):
    add_live_agent_config(bot, user["email"])
    mock_tracker.return_value = {
        "events": [
            {"event": "session_started"},
            {"event": "user", "text": "hi"},
            {"event": "bot", "text": "welcome to kairon!", "data": {}},
        ]
    }
    responses.add(
        "POST",
        "https://app.chatwoot.com/public/api/v1/inboxes/tSaxZWrxyFowmFHzWwhMwi5y/contacts",
        json={
            "source_id": "09c15b5f-c4a4-4d15-ba45-ce99bc7b1e71",
            "pubsub_token": "M31nmFCfo2wc5FonU3qGjonB",
            "id": 16951464,
            "name": "test@chat.com",
            "email": None,
        },
    )
    responses.add(
        "POST",
        "https://app.chatwoot.com/public/api/v1/inboxes/tSaxZWrxyFowmFHzWwhMwi5y/contacts/09c15b5f-c4a4-4d15-ba45-ce99bc7b1e71/conversations",
        json={
            "id": 2,
            "inbox_id": 14036,
            "contact_last_seen_at": 0,
            "status": "open",
            "agent_last_seen_at": 0,
            "messages": [],
            "contact": {
                "id": 16951464,
                "name": "test@chat.com",
                "email": None,
                "phone_number": None,
                "account_id": 69469,
                "created_at": "2022-05-04T15:40:58.190Z",
                "updated_at": "2022-05-04T15:40:58.190Z",
                "additional_attributes": {},
                "identifier": None,
                "custom_attributes": {},
                "last_activity_at": None,
                "label_list": [],
            },
        },
    )
    responses.add(
        "POST",
        "https://app.chatwoot.com/api/v1/accounts/12/conversations/2/messages",
        json={
            "id": 7487848,
            "content": "hello",
            "inbox_id": 14036,
            "conversation_id": 2,
            "message_type": 0,
            "content_type": "text",
            "content_attributes": {},
            "created_at": 1651679560,
            "private": False,
            "source_id": None,
            "sender": {
                "additional_attributes": {},
                "custom_attributes": {},
                "email": None,
                "id": 16951464,
                "identifier": None,
                "name": "test@chat.com",
                "phone_number": None,
                "thumbnail": "",
                "type": "contact",
            },
        },
    )

    with patch.object(KaironAgent, "handle_message") as mock_agent:
        mock_agent.side_effect = mock_agent_response
        mock_getbusinesshrs.side_effect = __mock_getbusinessdata_workingenabled
        mock_validatebusinesshours.side_effect = (
            __mock_validate_businessworkinghours_true
        )
        response = client.post(
            f"/api/bot/{bot}/chat",
            json={"data": "!@#$%^&*()"},
            headers={"Authorization": token_type + " " + token},
            timeout=0,
        )
        actual = response.json()
        assert actual["success"]
        assert actual["error_code"] == 0
        assert actual["data"]
        assert Utility.check_empty_string(actual["message"])
        assert isinstance(actual["data"]["nlu"], dict)
        assert actual["data"]["nlu"]["intent"]
        assert actual["data"]["nlu"]["entities"] == []
        assert actual["data"]["nlu"]["intent_ranking"]
        assert actual["data"]["nlu"]["response_selector"]
        assert actual["data"]["nlu"]["slots"]
        assert isinstance(actual["data"]["action"], list)
        assert actual["data"]["response"]
        assert not DeepDiff(
            actual["data"]["agent_handoff"],
            {
                "initiate": True,
                "type": "chatwoot",
                "additional_properties": {
                    "destination": 2,
                    "pubsub_token": "M31nmFCfo2wc5FonU3qGjonB",
                    "websocket_url": "wss://app.chatwoot.com/cable",
                    "inbox_id": 14036,
                },
            },
            ignore_order=True,
        )

        data = MeteringProcessor.get_logs(
            user["account"], bot=bot, metric_type="agent_handoff"
        )
        assert len(data["logs"]) > 0
        assert len(data["logs"]) == data["total"]
        assert (
                MeteringProcessor.get_metric_count(
                    user["account"], metric_type=MetricType.agent_handoff
                )
                > 0
        )


@responses.activate
@patch.object(SerializedTrackerAsDict, "serialise_tracker")
@patch("kairon.live_agent.chatwoot.ChatwootLiveAgent.getBusinesshours")
@patch.object(KaironAgent, "handle_message")
def test_chat_with_chatwoot_agent_fallback_existing_contact(
        mock_agent, mock_businesshours, mock_tracker
):
    mock_agent.side_effect = mock_agent_response
    mock_businesshours.side_effect = __mock_getbusinessdata_workingdisabled
    mock_tracker.return_value = {
        "events": [
            {"event": "session_started"},
            {"event": "user", "text": "hi"},
            {"event": "bot", "text": "welcome to kairon!", "data": {}},
        ]
    }
    responses.add(
        "POST",
        "https://app.chatwoot.com/public/api/v1/inboxes/tSaxZWrxyFowmFHzWwhMwi5y/contacts",
        json={
            "source_id": "09c15b5f-c4a4-4d15-ba45-ce99bc7b1e71",
            "pubsub_token": "M31nmFCfo2wc5FonU3qGjonB",
            "id": 16951464,
            "name": "test@chat.com",
            "email": None,
        },
    )
    responses.add(
        "POST",
        "https://app.chatwoot.com/public/api/v1/inboxes/tSaxZWrxyFowmFHzWwhMwi5y/contacts/09c15b5f-c4a4-4d15-ba45-ce99bc7b1e71/conversations",
        json={
            "id": 3,
            "inbox_id": 14036,
            "contact_last_seen_at": 0,
            "status": "open",
            "agent_last_seen_at": 0,
            "messages": [],
            "contact": {
                "id": 16951464,
                "name": "test@chat.com",
                "email": None,
                "phone_number": None,
                "account_id": 69469,
                "created_at": "2022-05-04T15:40:58.190Z",
                "updated_at": "2022-05-04T15:40:58.190Z",
                "additional_attributes": {},
                "identifier": None,
                "custom_attributes": {},
                "last_activity_at": None,
                "label_list": [],
            },
        },
    )
    responses.add(
        "POST",
        "https://app.chatwoot.com/api/v1/accounts/12/conversations/3/messages",
        json={
            "id": 7487848,
            "content": "who can i contact?",
            "inbox_id": 14036,
            "conversation_id": 3,
            "message_type": 0,
            "content_type": "text",
            "content_attributes": {},
            "created_at": 1651679560,
            "private": False,
            "source_id": None,
            "sender": {
                "additional_attributes": {},
                "custom_attributes": {},
                "email": None,
                "id": 16951464,
                "identifier": None,
                "name": "test@chat.com",
                "phone_number": None,
                "thumbnail": "",
                "type": "contact",
            },
        },
    )

    response = client.post(
        f"/api/bot/{bot}/chat",
        json={"data": "@#$%^&*()_"},
        headers={"Authorization": token_type + " " + token},
        timeout=0,
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"]
    assert Utility.check_empty_string(actual["message"])
    assert isinstance(actual["data"]["nlu"], dict)
    assert actual["data"]["nlu"]["intent"]
    assert actual["data"]["nlu"]["entities"] == []
    assert actual["data"]["nlu"]["intent_ranking"]
    assert actual["data"]["nlu"]["response_selector"]
    assert actual["data"]["nlu"]["slots"]
    assert isinstance(actual["data"]["action"], list)
    assert actual["data"]["response"]
    assert not DeepDiff(
        actual["data"]["agent_handoff"],
        {
            "initiate": True,
            "type": "chatwoot",
            "additional_properties": {
                "destination": 3,
                "pubsub_token": "M31nmFCfo2wc5FonU3qGjonB",
                "websocket_url": "wss://app.chatwoot.com/cable",
                "inbox_id": 14036,
            },
        },
        ignore_order=True,
    )
    data = MeteringProcessor.get_logs(
        user["account"], bot=bot, metric_type="agent_handoff"
    )
    assert len(data["logs"]) > 0
    assert len(data["logs"]) == data["total"]
    assert (
            MeteringProcessor.get_metric_count(
                user["account"], metric_type=MetricType.agent_handoff
            )
            == 2
    )


@responses.activate
def test_chat_with_live_agent():
    responses.add(
        "POST",
        "https://app.chatwoot.com/api/v1/accounts/12/conversations/2/messages",
        json={
            "id": 7487848,
            "content": "hello, please resolve my ticket",
            "inbox_id": 14036,
            "conversation_id": 2,
            "message_type": 0,
            "content_type": "text",
            "content_attributes": {},
            "created_at": 1651679560,
            "private": False,
            "source_id": None,
            "sender": {
                "additional_attributes": {},
                "custom_attributes": {},
                "email": None,
                "id": 16951464,
                "identifier": None,
                "name": "test@chat.com",
                "phone_number": None,
                "thumbnail": "",
                "type": "contact",
            },
        },
    )
    response = client.post(
        f"/api/bot/{bot}/agent/live/2",
        json={"data": "hello, please resolve my ticket"},
        headers={"Authorization": token_type + " " + token},
        timeout=0,
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"]
    assert Utility.check_empty_string(actual["message"])


@responses.activate
def test_chat_with_live_agent_failed_to_send_message():
    responses.add(
        "POST",
        "https://app.chatwoot.com/api/v1/accounts/12/conversations/2/messages",
        status=503,
        body="Temporarily unable to handle a request",
    )
    response = client.post(
        f"/api/bot/{bot}/agent/live/2",
        json={"data": "need help"},
        headers={"Authorization": token_type + " " + token},
        timeout=0,
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] == 422
    assert actual["data"] is None
    assert actual["message"] == "Failed to send message: Service Unavailable"


@responses.activate
def test_chat_with_live_agent_with_integration_token():
    access_token = chat_client_config["config"]["headers"]["authorization"][
        "access_token"
    ]
    token_type = chat_client_config["config"]["headers"]["authorization"]["token_type"]
    responses.add(
        "POST",
        "https://app.chatwoot.com/api/v1/accounts/12/conversations/2/messages",
        json={
            "id": 7487848,
            "content": "need help",
            "inbox_id": 14036,
            "conversation_id": 2,
            "message_type": 0,
            "content_type": "text",
            "content_attributes": {},
            "created_at": 1651679560,
            "private": False,
            "source_id": None,
            "sender": {
                "additional_attributes": {},
                "custom_attributes": {},
                "email": None,
                "id": 16951464,
                "identifier": None,
                "name": "test@chat.com",
                "phone_number": None,
                "thumbnail": "",
                "type": "contact",
            },
        },
    )
    response = client.post(
        f"/api/bot/{bot}/agent/live/2",
        json={"data": "need help"},
        headers={
            "Authorization": f"{token_type} {access_token}",
            "X-USER": "test@chat.com",
        },
        timeout=0,
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"]["response"]
    assert Utility.check_empty_string(actual["message"])


@responses.activate
@patch.object(KaironAgent, "handle_message")
def test_chat_with_chatwoot_agent_fallback_failed_to_initiate(mock_agent):
    mock_agent.side_effect = mock_agent_response
    responses.add(
        "POST",
        "https://app.chatwoot.com/public/api/v1/inboxes/tSaxZWrxyFowmFHzWwhMwi5y/contacts",
        json={
            "source_id": "09c15b5f-c4a4-4d15-ba45-ce99bc7b1e71",
            "pubsub_token": "M31nmFCfo2wc5FonU3qGjonB",
            "id": 16951464,
            "name": "test@chat.com",
            "email": None,
        },
    )
    responses.add(
        "POST",
        "https://app.chatwoot.com/public/api/v1/inboxes/tSaxZWrxyFowmFHzWwhMwi5y/contacts/09c15b5f-c4a4-4d15-ba45-ce99bc7b1e71/conversations",
        status=503,
        body="Temporarily unable to handle a request",
    )

    response = client.post(
        f"/api/bot/{bot}/chat",
        json={"data": "!@#$%^&*()"},
        headers={"Authorization": token_type + " " + token},
        timeout=0,
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"]
    assert Utility.check_empty_string(actual["message"])
    assert isinstance(actual["data"]["nlu"], dict)
    assert actual["data"]["nlu"]["intent"]
    assert actual["data"]["nlu"]["entities"] == []
    assert actual["data"]["nlu"]["intent_ranking"]
    assert actual["data"]["nlu"]["response_selector"]
    assert actual["data"]["nlu"]["slots"]
    assert isinstance(actual["data"]["action"], list)
    assert actual["data"]["response"]
    assert actual["data"]["agent_handoff"] == {
        "initiate": False,
        "type": "chatwoot",
        "additional_properties": None,
    }
    data = MeteringProcessor.get_logs(
        user["account"], bot=bot, metric_type="agent_handoff"
    )
    assert len(data["logs"]) == 3
    assert len(data["logs"]) == data["total"]
    assert (
            data["logs"][0]["exception"]
            == "Failed to create conversation: Service Unavailable"
    )


def test_chat_with_bot_after_reset_passwrd():
    user = AccountProcessor.get_complete_user_details("resetpaswrd@chat.com")
    bot = user["bots"]["account_owned"][0]["_id"]
    access_token = Authentication.create_access_token(
        data={"sub": "resetpaswrd@chat.com", "access-limit": ["/api/bot/.+/chat"]},
    )
    UserActivityLogger.add_log(
        a_type=UserActivityType.reset_password.value,
        account=1,
        email="resetpaswrd@chat.com",
        bot=bot,
    )
    response = client.post(
        f"/api/bot/{bot}/chat",
        json={"data": "Hi"},
        headers={"Authorization": f"{token_type} {access_token}", "X-USER": "testUser"},
    )
    actual = response.json()
    message = actual.get("message")
    error_code = actual.get("error_code")
    assert error_code == 401
    assert message == "Session expired. Please login again!"


def test_reload_after_reset_passwrd():
    user = AccountProcessor.get_complete_user_details("resetpaswrd@chat.com")
    bot = user["bots"]["account_owned"][0]["_id"]
    access_token, _, _, _ = Authentication.authenticate(
        "resetpaswrd@chat.com", "resetPswrd@12"
    )
    UserActivityLogger.add_log(
        a_type=UserActivityType.reset_password.value,
        account=1,
        email="resetpaswrd@chat.com",
        bot=bot,
    )
    reload_response = client.get(
        f"/api/bot/{bot}/reload",
        headers={"Authorization": token_type + " " + access_token},
    )
    reload_actual = reload_response.json()
    message = reload_actual.get("message")
    error_code = reload_actual.get("error_code")
    assert error_code == 401
    assert message == "Session expired. Please login again!"


def test_live_agent_after_reset_passwrd(monkeypatch):
    def login_limit(*args, **kwargs):
        return

    monkeypatch.setattr(
        UserActivityLogger, "is_login_within_cooldown_period", login_limit
    )

    user = AccountProcessor.get_complete_user_details("resetpaswrd@chat.com")
    bot = user["bots"]["account_owned"][0]["_id"]
    access_token, _, _, _ = Authentication.authenticate(
        "resetpaswrd@chat.com", "resetPswrd@12"
    )
    UserActivityLogger.add_log(
        a_type=UserActivityType.reset_password.value,
        account=1,
        email="resetpaswrd@chat.com",
        bot=bot,
    )
    live_response = client.post(
        f"/api/bot/{bot}/agent/live/2",
        json={"data": "need help"},
        headers={"Authorization": token_type + " " + access_token},
        timeout=0,
    )
    live_actual = live_response.json()
    message = live_actual.get("message")
    error_code = live_actual.get("error_code")
    assert error_code == 401
    assert message == "Session expired. Please login again!"


def test_get_chat_history():
    access_token = chat_client_config["config"]["headers"]["authorization"][
        "access_token"
    ]
    token_type = chat_client_config["config"]["headers"]["authorization"]["token_type"]
    events = [
        {"event": "session_started", "timestamp": 1656992881.55342},
        {"event": "user", "timestamp": 1656992882.02479, "text": "hi"},
        {"event": "bot", "timestamp": 1656992882.16756, "text": "Welcome to SE bot"},
        {
            "event": "user",
            "timestamp": 1656993828.00259,
            "text": "what are the medium priority items",
        },
        {
            "event": "bot",
            "timestamp": 1656993958.06978,
            "text": "I have failed to process your request",
        },
    ]

    with patch.object(ChatUtils, "get_last_session_conversation") as mocked:
        mocked.return_value = events, "connected to db"
        response = client.get(
            f"/api/bot/{bot}/conversation",
            headers={"Authorization": token_type + " " + token},
            timeout=0,
        )
        actual = response.json()
        assert actual["success"]
        assert actual["error_code"] == 0
        assert actual["data"] == events
        assert actual["data"]
        assert actual["message"]

        response = client.get(
            f"/api/bot/{bot}/conversation",
            headers={"Authorization": f"{token_type} {access_token}"},
            timeout=0,
        )
        actual = response.json()
        assert actual["success"]
        assert actual["error_code"] == 0
        assert actual["data"] == events
        assert actual["data"]
        assert actual["message"]


def test_get_chat_history_empty():
    response = client.get(
        f"/api/bot/{bot}/conversation",
        headers={"Authorization": token_type + " " + token},
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert not actual["data"]
    assert not actual["message"]


def test_get_chat_history_user_exception():
    def _raise_err(*args, **kwargs):
        raise AppException("Mongo object out of memory")

    with patch.object(ChatUtils, "get_last_session_conversation") as mocked:
        mocked.side_effect = _raise_err
        response = client.get(
            f"/api/bot/{bot3}/conversation",
            headers={"Authorization": f"{token_type} {token}"},
        )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] == 422
    assert actual["data"] is None
    assert actual["message"] == "Mongo object out of memory"


def test_get_chat_history_http_error(monkeypatch):
    def login_limit(*args, **kwargs):
        return

    monkeypatch.setattr(
        UserActivityLogger, "is_login_within_cooldown_period", login_limit
    )
    user = AccountProcessor.get_complete_user_details("resetpaswrd@chat.com")
    bot = user["bots"]["account_owned"][0]["_id"]
    access_token, _, _, _ = Authentication.authenticate(
        "resetpaswrd@chat.com", "resetPswrd@12"
    )
    UserActivityLogger.add_log(
        a_type=UserActivityType.reset_password.value,
        account=1,
        email="resetpaswrd@chat.com",
        bot=bot,
    )
    reload_response = client.get(
        f"/api/bot/{bot}/conversation",
        headers={"Authorization": token_type + " " + access_token},
    )
    reload_actual = reload_response.json()
    message = reload_actual.get("message")
    error_code = reload_actual.get("error_code")
    assert error_code == 401
    assert message == "Session expired. Please login again!"


@responses.activate
@patch("kairon.live_agent.chatwoot.ChatwootLiveAgent.getBusinesshours")
@patch("kairon.live_agent.chatwoot.ChatwootLiveAgent.validate_businessworkinghours")
@patch.object(KaironAgent, "handle_message")
def test_chat_with_chatwoot_agent_outof_workinghours(
        mock_agent, mock_validatebusiness, mock_getbusiness
):
    add_live_agent_config(bot, user["email"])
    responses.add(
        "POST",
        "https://app.chatwoot.com/public/api/v1/inboxes/tSaxZWrxyFowmFHzWwhMwi5y/contacts",
        json={
            "source_id": "09c15b5f-c4a4-4d15-ba45-ce99bc7b1e71",
            "pubsub_token": "M31nmFCfo2wc5FonU3qGjonB",
            "id": 16951464,
            "name": "test@chat.com",
            "email": None,
        },
    )
    responses.add(
        "POST",
        "https://app.chatwoot.com/public/api/v1/inboxes/tSaxZWrxyFowmFHzWwhMwi5y/contacts/09c15b5f-c4a4-4d15-ba45-ce99bc7b1e71/conversations",
        json={
            "id": 2,
            "inbox_id": 14036,
            "contact_last_seen_at": 0,
            "status": "open",
            "agent_last_seen_at": 0,
            "messages": [],
            "contact": {
                "id": 16951464,
                "name": "test@chat.com",
                "email": None,
                "phone_number": None,
                "account_id": 69469,
                "created_at": "2022-05-04T15:40:58.190Z",
                "updated_at": "2022-05-04T15:40:58.190Z",
                "additional_attributes": {},
                "identifier": None,
                "custom_attributes": {},
                "last_activity_at": None,
                "label_list": [],
            },
        },
    )
    responses.add(
        "POST",
        "https://app.chatwoot.com/api/v1/accounts/12/conversations/2/messages",
        json={
            "id": 7487848,
            "content": "hello",
            "inbox_id": 14036,
            "conversation_id": 2,
            "message_type": 0,
            "content_type": "text",
            "content_attributes": {},
            "created_at": 1651679560,
            "private": False,
            "source_id": None,
            "sender": {
                "additional_attributes": {},
                "custom_attributes": {},
                "email": None,
                "id": 16951464,
                "identifier": None,
                "name": "test@chat.com",
                "phone_number": None,
                "thumbnail": "",
                "type": "contact",
            },
        },
    )
    mock_agent.side_effect = mock_agent_response
    mock_getbusiness.side_effect = __mock_getbusinessdata_workingenabled
    mock_validatebusiness.side_effect = __mock_validate_businessworkinghours
    response = client.post(
        f"/api/bot/{bot}/chat",
        json={"data": "!@#$%^&*()"},
        headers={"Authorization": token_type + " " + token},
        timeout=0,
    )
    actual = response.json()
    assert (
            actual["data"]["agent_handoff"]["businessworking"]
            == "We are unavailable at the moment. In case of any query related to Sales, gifting or enquiry of order, please connect over following whatsapp number +912929393 ."
    )


@responses.activate
def test_instagram_comment():
    def _mock_validate_hub_signature(*args, **kwargs):
        return True

    message = "@kairon_user_123 Thanks for reaching us, please check your inbox"
    access_token = "EAAGa50I7D7cBAJ4AmXOhYAeOOZAyJ9fxOclQmn52hBwrOJJWBOxuJNXqQ2uN667z4vLekSEqnCQf41hcxKVZAe2pAZBrZCTENEj1IBe1CHEcG7J33ZApED9Tj9hjO5tE13yckNa8lP3lw2IySFqeg6REJR3ZCJUvp2h03PQs4W5vNZBktWF3FjQYz5vMEXLPzAFIJcZApBtq9wZDZD"
    responses.add(
        "POST",
        f"https://graph.facebook.com/v2.12/18009764417219041/replies?message={message}&access_token={access_token}",
        json={}
    )
    responses.add(
        "POST", f"https://graph.facebook.com/v2.12/me/messages?access_token={access_token}", json={}
    )

    with patch.object(LiveAgentHandler, "check_live_agent_active", _mock_check_live_agent_active):
        with patch.object(InstagramHandler, "validate_hub_signature", _mock_validate_hub_signature):
            response = client.post(
                f"/api/bot/instagram/{bot}/{token}",
                headers={"hub.verify_token": "valid"},
                json={
                    "entry": [
                        {
                            "id": "17841456706109718",
                            "time": 1707144192,
                            "changes": [
                                {
                                    "value": {
                                        "from": {
                                            "id": "6489091794524304",
                                            "username": "kairon_user_123"
                                        },
                                        "media": {
                                            "id": "17859719991451321",
                                            "media_product_type": "REELS"
                                        },
                                        "id": "18009764417219041",
                                        "text": "Hi"
                                    },
                                    "field": "comments"
                                }
                            ]
                        }
                    ],
                    "object": "instagram"
                })
            time.sleep(5)

            actual = response.json()
            print(f"Actual response for instagram is {actual}")
            assert actual == 'success'
            assert MeteringProcessor.get_metric_count(user['account'], metric_type=MetricType.prod_chat,
                                                      channel_type="instagram") > 0


@responses.activate
def test_instagram_comment_without_post_comment():
    def _mock_validate_hub_signature(*args, **kwargs):
        return True

    message = "@kairon_user_123 Thanks for reaching us, please check your inbox"
    access_token = "EAAGa50I7D7cBAJ4AmXOhYAeOOZAyJ9fxOclQmn52hBwrOJJWBOxuJNXqQ2uN667z4vLekSEqnCQf41hcxKVZAe2pAZBrZCTENEj1IBe1CHEcG7J33ZApED9Tj9hjO5tE13yckNa8lP3lw2IySFqeg6REJR3ZCJUvp2h03PQs4W5vNZBktWF3FjQYz5vMEXLPzAFIJcZApBtq9wZDZD"
    responses.add(
        "POST",
        f"https://graph.facebook.com/v2.12/18009764417219041/replies?message={message}&access_token={access_token}",
        json={}
    )
    responses.add(
        "POST", f"https://graph.facebook.com/v2.12/me/messages?access_token={access_token}", json={}
    )

    with patch.object(LiveAgentHandler, "check_live_agent_active", _mock_check_live_agent_active):
        with patch.object(InstagramHandler, "validate_hub_signature", _mock_validate_hub_signature):
            response = client.post(
                f"/api/bot/instagram/{bot}/{token}",
                headers={"hub.verify_token": "valid"},
                json={
                    "entry": [
                        {
                            "id": "17841456706109718",
                            "time": 1707144192,
                            "changes": [
                                {
                                    "value": {
                                        "from": {
                                            "id": "6489091794524304",
                                            "username": "kairon_user_123"
                                        },
                                        "media": {
                                            "id": "17859719991451321",
                                            "media_product_type": "REELS"
                                        },
                                        "id": "18009764417219041",
                                        "text": "Hi"
                                    },
                                    "field": "comments"
                                }
                            ]
                        }
                    ],
                    "object": "instagram"
                })
            time.sleep(5)

            actual = response.json()
            print(f"Actual response for instagram is {actual}")
            assert actual == 'success'
            assert MeteringProcessor.get_metric_count(user['account'], metric_type=MetricType.prod_chat,
                                                      channel_type="instagram") > 0


@responses.activate
def test_instagram_comment_with_parent_comment():
    def _mock_validate_hub_signature(*args, **kwargs):
        return True

    with patch.object(LiveAgentHandler, "check_live_agent_active", _mock_check_live_agent_active):
        with patch.object(InstagramHandler, "validate_hub_signature", _mock_validate_hub_signature):
            responses.add(
                "GET",
                json={"data": {"status": False}},
                url=f"{Utility.environment['live_agent']['url']}/conversation/status/*"

            )

            response = client.post(
                f"/api/bot/instagram/{bot}/{token}",
                headers={"hub.verify_token": "valid"},
                json={
                    "entry": [
                        {
                            "id": "17841456706109718",
                            "time": 1707144192,
                            "changes": [
                                {
                                    "value": {
                                        "from": {
                                            "id": "6489091794524304",
                                            "username": "_hdg_photography"
                                        },
                                        "media": {
                                            "id": "17859719991451973",
                                            "media_product_type": "REELS"
                                        },
                                        "id": "18009764417219042",
                                        "parent_id": "18009764417219041",
                                        "text": "Hi"
                                    },
                                    "field": "comments"
                                }
                            ]
                        }
                    ],
                    "object": "instagram"
                })

            actual = response.json()
            print(f"Actual response for instagram is {actual}")
            assert actual == 'success'
            assert MeteringProcessor.get_metric_count(user['account'], metric_type=MetricType.prod_chat,
                                                      channel_type="instagram") > 0


def test_chat_when_botownerchanged():
    user1 = "test@chat.com"
    user2 = "test1@chat.com"
    access_token, _ = Authentication.generate_integration_token(
        bot, "test@chat.com", name="integration_token_for_chat_service_botownerchanged"
    )
    AccountProcessor.allow_bot_and_generate_invite_url(bot, user2, user1, user['account'], ACCESS_ROLES.ADMIN)
    AccountProcessor.transfer_ownership(user['account'], bot, user1, user2)
    response = client.post(
        f"/api/bot/{bot}/chat",
        json={"data": "Hi"},
        headers={"Authorization": token_type + " " + access_token, 'X-USER': "test"},
        timeout=0,
    )
    actual = response.json()
    owner = AccountProcessor.get_bot_owner(bot)
    assert owner['accessor_email'] == user2
    assert actual["success"]
    assert not actual["error_code"]
    assert actual["data"]
    assert not actual["message"]


@pytest.mark.asyncio
async def _mock_check_live_agent_active_true(*args, **kwargs):
    return True


@responses.activate
def test_channel_chat_when_live_agent_disabled():
    def _mock_validate_hub_signature(*args, **kwargs):
        return True

    Utility.environment['live_agent']['enable'] = False
    with patch.object(LiveAgentHandler, "check_live_agent_active", _mock_check_live_agent_active_true):
        with mock.patch(
                'kairon.shared.live_agent.live_agent.LiveAgentHandler.process_live_agent') as mock_process_live_agent:
            with patch.object(InstagramHandler, "validate_hub_signature", _mock_validate_hub_signature):
                response = client.post(
                    f"/api/bot/instagram/{bot}/{token}",
                    headers={"hub.verify_token": "valid"},
                    json={
                        "entry": [
                            {
                                "id": "17841456706109718",
                                "time": 1707144192,
                                "changes": [
                                    {
                                        "value": {
                                            "from": {
                                                "id": "6489091794524304",
                                                "username": "_hdg_photography"
                                            },
                                            "media": {
                                                "id": "18013303267972611",
                                                "media_product_type": "REELS"
                                            },
                                            "id": "18009764417219042",
                                            "parent_id": "18009764417219041",
                                            "text": "Hi"
                                        },
                                        "field": "comments"
                                    }
                                ]
                            }
                        ],
                        "object": "instagram"
                    })

                actual = response.json()

                mock_process_live_agent.assert_not_called()

@pytest.mark.asyncio
@patch.object(EndpointConfig, "request")
async def test_chat_with_action(mock_action):
    from kairon.chat.agent_processor import AgentProcessor
    from kairon.chat.utils import ChatUtils
    from rasa.core.channels import UserMessage

    response_text = "Kairon is a Gen AI Platform"
    mock_action.return_value = {"event": [], "responses": [{"text": response_text, 'buttons': [], 'elements': [], 'custom': {}, 'template': None,
         'response': None, 'image': None, 'attachment': None}]}

    user_id = "test_action"
    model = AgentProcessor.get_agent(bot)
    metadata = ChatUtils.get_metadata(user["account"], bot, False, {})
    msg = UserMessage("Kairon", sender_id=user_id, metadata=metadata)
    response = await model.handle_message(msg)
    assert response
    events = await model.tracker_store._tracker_store._retrieve(user_id, False)
    assert events
    for event in events:
        if event['event'] == 'bot':
            assert event['text'] == response_text
            assert event['metadata']['utter_action'] == 'google_search_action'
            break

@pytest.mark.asyncio
@patch("kairon.shared.chat.agent.agent_flow.AgenticFlow.__init__", return_value=None)
@patch("kairon.shared.chat.agent.agent_flow.AgenticFlow.execute_rule", new_callable=AsyncMock)
async def test_agentic_flow_api_call(mock_exec_rule, mock_init):
    mock_exec_rule.return_value = [{'text': 'Hi'}], []
    response = client.post(
        f"/api/bot/{bot}/exec/flow",
        headers={"Authorization": token_type + " " + token},
        json={"name": "test_flow"},
    )
    actual = response.json()
    print(actual)
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"]
    assert actual["message"] == "Rule executed successfully!"
    assert actual["data"]["responses"] == [{'text': 'Hi'}]


@pytest.mark.asyncio
@patch("kairon.shared.chat.agent.agent_flow.AgenticFlow.__init__", return_value=None)
@patch("kairon.shared.chat.agent.agent_flow.AgenticFlow.execute_rule", new_callable=AsyncMock)
async def test_agentic_flow_api_call_sender_id_passed_as_is(mock_exec_rule, mock_init):
    mock_exec_rule.return_value = [{'text': 'Hi'}], []
    encrypted_sender_id = Utility.encrypt_message("user@example.com")
    for sender_id in ["user@example.com", encrypted_sender_id]:
        response = client.post(
            f"/api/bot/{bot}/exec/flow",
            headers={"Authorization": token_type + " " + token},
            json={"name": "test_flow", "sender_id": sender_id},
        )
        actual = response.json()
        assert actual["success"]
        assert mock_init.call_args[0][2] == sender_id


@pytest.fixture
def store_page_customer():
    from kairon.shared.data.data_objects import CustomerDetails
    customer = MagicMock(spec=CustomerDetails)
    customer.bot = bot
    customer.sender_id = "27831111111"
    app.dependency_overrides[Authentication.validate_store_page_token] = lambda: customer
    yield customer
    app.dependency_overrides.pop(Authentication.validate_store_page_token, None)


@pytest.mark.asyncio
@patch("kairon.shared.chat.agent.agent_flow.AgenticFlow.__init__", return_value=None)
@patch("kairon.shared.chat.agent.agent_flow.AgenticFlow.execute_rule", new_callable=AsyncMock)
async def test_store_page_agentic_flow_api_call(mock_exec_rule, mock_init, store_page_customer):
    mock_exec_rule.return_value = [{'text': 'Hi'}], []
    response = client.post(
        f"/api/bot/{bot}/store_page/exec/flow",
        json={"name": "test_flow", "slot_vals": {"a": "b"}},
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["message"] == "Rule executed successfully!"
    assert actual["data"]["responses"] == [{'text': 'Hi'}]
    assert actual["data"]["errors"] == []
    mock_init.assert_called_once_with(bot, {"a": "b"}, None)
    mock_exec_rule.assert_awaited_once_with("test_flow")


@pytest.mark.asyncio
@patch("kairon.shared.chat.agent.agent_flow.AgenticFlow.__init__", return_value=None)
@patch("kairon.shared.chat.agent.agent_flow.AgenticFlow.execute_rule", new_callable=AsyncMock)
async def test_store_page_agentic_flow_api_call_encrypted_sender_id_decrypted(mock_exec_rule, mock_init, store_page_customer):
    mock_exec_rule.return_value = [{'text': 'Hi'}], []
    response = client.post(
        f"/api/bot/{bot}/store_page/exec/flow",
        json={"name": "test_flow", "sender_id": Utility.encrypt_message("user@example.com")},
    )
    assert response.json()["success"]
    assert mock_init.call_args[0][2] == "user@example.com"


@pytest.mark.asyncio
@patch("kairon.shared.chat.agent.agent_flow.AgenticFlow.__init__", return_value=None)
@patch("kairon.shared.chat.agent.agent_flow.AgenticFlow.execute_rule", new_callable=AsyncMock)
async def test_store_page_agentic_flow_api_call_plain_sender_id_passed_as_is(mock_exec_rule, mock_init, store_page_customer):
    mock_exec_rule.return_value = [{'text': 'Hi'}], []
    response = client.post(
        f"/api/bot/{bot}/store_page/exec/flow",
        json={"name": "test_flow", "sender_id": "user@example.com"},
    )
    assert response.json()["success"]
    assert mock_init.call_args[0][2] == "user@example.com"


@pytest.mark.asyncio
@patch("kairon.shared.chat.agent.agent_flow.AgenticFlow.execute_rule", new_callable=AsyncMock)
async def test_store_page_agentic_flow_api_call_requires_store_page_token(mock_exec_rule):
    response = client.post(
        f"/api/bot/{bot}/store_page/exec/flow",
        json={"name": "test_flow"},
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] == 401
    assert actual["message"] == "Store page token is missing"
    mock_exec_rule.assert_not_awaited()


STORE_PAGE_CHAT_SENDER = "27832222222"


async def _store_page_token_from_action(bot_id: str, sender_id: str) -> str:
    """Token as issued by ActionStorePage.execute."""
    from kairon.actions.definitions.store_page import ActionStorePage
    from kairon.shared.actions.data_objects import StorePageAction
    from rasa_sdk.executor import CollectingDispatcher

    StorePageAction.objects(bot=bot_id, name="chat_token_action").delete()
    StorePageAction(name="chat_token_action", page_name="product_page", identifier_slot="product_id",
                    bot=bot_id, user="test@chat.com").save()
    tracker = MagicMock()
    tracker.sender_id = sender_id
    tracker.get_slot.side_effect = lambda k: {"product_id": "P-001"}.get(k)
    tracker.get_intent_of_latest_message.return_value = "test_intent"
    tracker.latest_message = {"text": "show catalog"}
    with patch("kairon.shared.actions.data_objects.ActionServerLogs.save"):
        slots = await ActionStorePage(bot_id, "chat_token_action").execute(
            CollectingDispatcher(), tracker, {}, action_call={})
    return slots["temp_token"]


def _store_page_token_from_order_url(bot_id: str, sender_id: str) -> str:
    """Token as issued in the order-payment store page URL."""
    from kairon.shared.data.customer_order_processor import CustomerOrderProcessor

    url = CustomerOrderProcessor._generate_store_page_url(bot_id, sender_id, "product_page")
    return url.rsplit("/", 1)[-1]


@pytest.fixture
def registered_store_page_customer():
    from kairon.shared.data.data_objects import CustomerDetails
    CustomerDetails.objects(bot=bot, sender_id=STORE_PAGE_CHAT_SENDER).delete()
    CustomerDetails(bot=bot, sender_id=STORE_PAGE_CHAT_SENDER).save()
    yield
    CustomerDetails.objects(bot=bot, sender_id=STORE_PAGE_CHAT_SENDER).delete()


@pytest.mark.asyncio
@pytest.mark.parametrize("producer", ["action", "order_url"])
@patch("kairon.chat.utils.ChatUtils.chat", new_callable=AsyncMock)
async def test_store_page_chat_with_token_from_each_producer(mock_chat, producer, registered_store_page_customer):
    """Store page token has a customer sender id as `sub` (no application account) and must reach /store_page/chat."""
    mock_chat.return_value = {"response": [{"text": "Hello"}]}
    if producer == "action":
        store_token = await _store_page_token_from_action(bot, STORE_PAGE_CHAT_SENDER)
    else:
        store_token = _store_page_token_from_order_url(bot, STORE_PAGE_CHAT_SENDER)

    response = client.post(
        f"/api/bot/{bot}/store_page/chat",
        json={"data": "Hi"},
        headers={"Authorization": "Bearer " + store_token},
    )
    actual = response.json()
    assert actual["success"], actual
    assert actual["error_code"] == 0
    assert actual["data"] == {"response": [{"text": "Hello"}]}
    args = mock_chat.call_args[0]
    assert args[0] == "Hi"
    assert args[1] == AccountProcessor.get_bot(bot)["account"]
    assert args[2] == bot
    assert args[3] == STORE_PAGE_CHAT_SENDER
    assert args[4] is False


@pytest.mark.asyncio
@patch("kairon.chat.utils.ChatUtils.chat", new_callable=AsyncMock)
async def test_store_page_chat_token_bound_to_other_bot(mock_chat, registered_store_page_customer):
    store_token = _store_page_token_from_order_url(bot, STORE_PAGE_CHAT_SENDER)
    other_bot = "6a0000000000000000000001"
    response = client.post(
        f"/api/bot/{other_bot}/store_page/chat",
        json={"data": "Hi"},
        headers={"Authorization": "Bearer " + store_token},
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] in (401, 403)
    mock_chat.assert_not_awaited()


@pytest.mark.asyncio
@patch("kairon.chat.utils.ChatUtils.chat", new_callable=AsyncMock)
async def test_store_page_chat_token_unregistered_customer(mock_chat):
    from kairon.shared.data.data_objects import CustomerDetails
    CustomerDetails.objects(bot=bot, sender_id=STORE_PAGE_CHAT_SENDER).delete()
    store_token = _store_page_token_from_order_url(bot, STORE_PAGE_CHAT_SENDER)
    response = client.post(
        f"/api/bot/{bot}/store_page/chat",
        json={"data": "Hi"},
        headers={"Authorization": "Bearer " + store_token},
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] in (401, 403)
    mock_chat.assert_not_awaited()


@pytest.mark.asyncio
@patch("kairon.chat.utils.ChatUtils.chat", new_callable=AsyncMock)
async def test_store_page_chat_token_denied_on_sub_path(mock_chat, registered_store_page_customer):
    store_token = _store_page_token_from_order_url(bot, STORE_PAGE_CHAT_SENDER)
    response = client.post(
        f"/api/bot/{bot}/store_page/chat/media",
        data={"data": "{}", "metadata": "{}"},
        files={"files": ("a.txt", b"x")},
        headers={"Authorization": "Bearer " + store_token},
    )
    assert not response.json()["success"]
    mock_chat.assert_not_awaited()


@pytest.mark.asyncio
@patch("kairon.chat.utils.ChatUtils.chat", new_callable=AsyncMock)
async def test_store_page_token_denied_on_legacy_chat(mock_chat, registered_store_page_customer):
    store_token = _store_page_token_from_order_url(bot, STORE_PAGE_CHAT_SENDER)
    response = client.post(
        f"/api/bot/{bot}/chat",
        json={"data": "Hi"},
        headers={"Authorization": "Bearer " + store_token},
    )
    assert not response.json()["success"]
    mock_chat.assert_not_awaited()


@pytest.mark.asyncio
@patch("kairon.chat.utils.ChatUtils.chat", new_callable=AsyncMock)
async def test_store_page_chat_rejects_login_token(mock_chat):
    response = client.post(
        f"/api/bot/{bot}/store_page/chat",
        json={"data": "Hi"},
        headers={"Authorization": token_type + " " + token},
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] == 401
    mock_chat.assert_not_awaited()


@pytest.mark.asyncio
@patch("kairon.shared.chat.agent.agent_flow.AgenticFlow.execute_rule", new_callable=AsyncMock)
async def test_store_page_agentic_flow_api_call_rejects_login_token(mock_exec_rule):
    response = client.post(
        f"/api/bot/{bot}/store_page/exec/flow",
        headers={"Authorization": token_type + " " + token},
        json={"name": "test_flow"},
    )
    actual = response.json()
    assert not actual["success"]
    assert actual["error_code"] == 401
    mock_exec_rule.assert_not_awaited()


@pytest.mark.asyncio
async def test_media_download_success():
    from starlette.responses import StreamingResponse

    from kairon.chat.routers.web_client import media_download
    from kairon.shared.chat.user_media import UserMedia

    fake_buffer = BytesIO(b"hello world")
    download_name = "media_123.txt"
    extension = ".txt"

    with patch.object(
        UserMedia,
        "get_media_content_buffer",
        new_callable=AsyncMock,
    ) as mock_get:
        mock_get.return_value = (fake_buffer, download_name, extension)

        dummy_user = MagicMock()
        response = await media_download(
            bot="bot1",
            media_id="123",
            current_user=dummy_user
        )

    assert isinstance(response, StreamingResponse)

    hdr = response.headers
    assert hdr["content-disposition"] == f"attachment; filename={download_name}"
    assert hdr["X-Content-Name"] == download_name
    assert hdr["X-Content-Extension"] == extension

    chunks = []
    async for chunk in response.body_iterator:
        chunks.append(chunk)
    body = b"".join(chunks)
    assert body == b"hello world"

@pytest.mark.asyncio
async def test_media_download_not_found():

    from kairon.chat.routers.web_client import media_download
    from kairon.shared.chat.user_media import UserMedia
    with patch.object(
        UserMedia,
        "get_media_content_buffer",
        new_callable=AsyncMock,
    ) as mock_get:

        mock_get.side_effect = Exception("oops")

        dummy_user = MagicMock()
        with pytest.raises(HTTPException) as excinfo:
            await media_download(
                bot="bot1",
                media_id="does_not_exist",
                current_user=dummy_user
            )

    exc = excinfo.value
    assert exc.status_code == 404
    assert exc.detail == "File not found or error downloading file"



@patch("kairon.shared.chat.user_media.UserMedia.upload_media_contents", new_callable=AsyncMock)
def test_chat_media(mock_upload_media):
    mock_upload_media.return_value = ['12342'], ['hapa']
    data_field = json.dumps('hi')
    metadata_field = json.dumps({"foo": "bar"})
    files = [("files", ("dummy.txt", b"", "text/plain"))]

    response = client.post(
        f"/api/bot/{bot}/chat/media",
        data={"data": data_field, "metadata": metadata_field},
        files=files,
        headers={"Authorization": f"{token_type} {token}"},
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"]
    assert Utility.check_empty_string(actual["message"])
    assert mock_upload_media.called_once()

@patch("kairon.chat.utils.ChatUtils.handle_media_agentic_flow", new_callable=AsyncMock)
def test_agentic_flow_media(mock_media_agentic_flow):
    mock_media_agentic_flow.return_value = {'text': 'hello'}, None
    files = [("files", ("dummy.txt", b"", "text/plain"))]

    response = client.post(
        f"/api/bot/{bot}/chat/exec/flow/media",
        data={"name": 'test_flow_name', "sender_id": "spandan"},
        files=files,
        headers={"Authorization": f"{token_type} {token}"},
    )
    actual = response.json()
    assert actual["success"]
    assert actual["error_code"] == 0
    assert actual["data"]
    mock_media_agentic_flow.assert_called_once()

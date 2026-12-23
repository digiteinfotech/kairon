import os

import pytest
from unittest.mock import patch, MagicMock

from mongomock.object_id import ObjectId

from kairon.async_callback.utils import CallbackUtility
from kairon.shared.actions.models import ActionParameterType
from mongoengine import connect
from kairon import Utility
from kairon.async_callback.exceptions import CallbackException

os.environ["system_file"] = "./tests/testing_data/system.yaml"
Utility.load_environment()

from kairon.shared.data.audit.data_objects import AuditLogData
from kairon.shared.data.constant import AuditlogActions
from kairon.shared.data.processor import MongoProcessor

from kairon.chat.handlers.channels.whatsapp import Whatsapp
from kairon.exceptions import AppException
from kairon.shared.callback.data_objects import (
    check_nonempty_string,
    encrypt_secret,
    decrypt_secret,
    xor_encrypt_secret,
    xor_decrypt_secret,
    CallbackConfig,
    CallbackData,
    CallbackRecordStatusType,
    CallbackLog, validate_redirect_config,
)
from uuid6 import uuid7


@pytest.fixture(autouse=True)
def mock_environment(monkeypatch):

    connect(**Utility.mongoengine_connection(Utility.environment['database']["url"]))
    callback_data_1 = {"action_name": "callback_action1", "callback_name": "callback_script2",
                       "bot": "6697add6b8e47524eb983373", "sender_id": "5489844732", "channel": "telegram",
                       "metadata": {"happy": "i am happy : )"}, "identifier": "019107c7570577a6b0f279b4038c4a8f",
                       "callback_url": "http://localhost:5059/callback/d/01916946f81c7eba899dd82b45350784/VQEBBAcPVwVeD18HB1IBUVNeVVsLUgBUBABZV1JSBFM=",
                       "execution_mode": "sync"}
    callback_data_2 = {"action_name": "callback_action2", "callback_name": "callback_script3",
                       "bot": "6697add6b8e47524eb983373", "sender_id": "5489844732", "channel": "telegram",
                       "metadata": {"happy": "i am happy : )"}, "identifier": "019107c7570577a6b0f279b4038c4a8a",
                       "callback_url": "http://localhost:5059/callback/d/01916946f81c7eba899dd82b45350784/VQEBBAcPVwVeD18HB1IBUVNeVVsLUgBUBABZV1JSBFM=",
                       "execution_mode": "sync"}
    callback_config_1 = {"name": "callback_script2",
                         "pyscript_code": "bot_response = f\"{req['dynamic_param']} {metadata['happy']}\"",
                         "validation_secret": encrypt_secret("0191695805617deabc2ba8ea5ee774da"),
                         "execution_mode": "sync", "bot": "6697add6b8e47524eb983373"}
    callback_config_2 = {"name": "callback_script3",
                         "pyscript_code": "bot_response = f\"{req['dynamic_param']} {metadata['happy']}\"",
                         "validation_secret": encrypt_secret("0191695805617deabc2ba8ea5ee774da"),
                         "execution_mode": "async", "bot": "6697add6b8e47524eb983373"}

    CallbackData.objects.insert(CallbackData(**callback_data_1))
    CallbackConfig.objects.insert(CallbackConfig(**callback_config_1))
    CallbackData.objects.insert(CallbackData(**callback_data_2))
    CallbackConfig.objects.insert(CallbackConfig(**callback_config_2))


from kairon.async_callback.channel_message_dispacher import ChannelMessageDispatcher


def test_check_nonempty_string():
    with pytest.raises(AppException):
        check_nonempty_string("")
    with pytest.raises(AppException):
        check_nonempty_string(None)
    check_nonempty_string("valid_string")


def test_encrypt_secret():
    secret = "my_secret"
    encrypted = encrypt_secret(secret)
    decrypted_secret = decrypt_secret(encrypted)
    assert len(encrypted) == 100
    assert decrypted_secret == secret

def test_xor_encrypt_secret():
    secret = "my_secret"
    encrypted = xor_encrypt_secret(secret)
    decrypted_secret = xor_decrypt_secret(encrypted)
    assert decrypted_secret == secret

@patch("kairon.shared.callback.data_objects.CallbackConfig.save", MagicMock())
def test_create_callback_config():
    data = {
        "bot": "test_bot",
        "name": "test_name",
        "pyscript_code": "print('Hello, World!')",
    }
    result = CallbackConfig.create_entry(**data)
    assert result["name"] == data["name"]
    assert result["bot"] == data["bot"]
    assert result["pyscript_code"] == data["pyscript_code"]


@patch("kairon.shared.callback.data_objects.CallbackConfig.objects")
def test_get_callback_config(mock_objects):
    mock_entry = MagicMock()
    mock_entry.to_mongo.return_value.to_dict.return_value = {
        "name": "test_name",
        "bot": "test_bot",
        "_id": "myid"
    }
    mock_objects.return_value.first.return_value = mock_entry

    result = CallbackConfig.get_entry("test_bot", "test_name")
    assert result["name"] == "test_name"
    assert result["bot"] == "test_bot"


@patch("kairon.shared.callback.data_objects.CallbackConfig.objects")
def test_get_callback_config_not_found(mock_objects):
    mock_objects.return_value.first.return_value = None
    with pytest.raises(AppException):
        CallbackConfig.get_entry("test_bot", "test_name")


@patch("kairon.shared.callback.data_objects.CallbackData.save", MagicMock())
@patch("kairon.shared.callback.data_objects.CallbackConfig.get_auth_token", MagicMock(return_value=("auth_token", False)))
def test_create_callback_data():
    data = {
        "name": "test_action",
        "callback_config_name": "test_callback",
        "bot": "test_bot",
        "sender_id": "sender_123",
        "channel": "test_channel",
        "metadata": {}
    }
    url, identifier, is_standalone = CallbackData.create_entry(**data)
    assert "/callback/d" in url
    assert "/auth_token" in url


def test_get_value_from_json():
    json_obj = {"key1": {"key2": "value"}}
    path = "key1.key2"
    assert CallbackData.get_value_from_json(json_obj, path) == "value"

    json_obj = {"key1": {"key2": {
        "apple": 'my apple',
        "banana": 'my banana',
    }}}
    path = "key1.key2.banana"
    assert CallbackData.get_value_from_json(json_obj, path) == "my banana"

    json_obj = {"key1": {"key2": ["value0", "value1", "value2"]}}
    path = "key1.key2.1"
    assert CallbackData.get_value_from_json(json_obj, path) == "value1"

    json_obj = {"key1": {"key2": {"key3": "value"}}}
    path = "key1.key2.key4"
    with pytest.raises(CallbackException,match=r"Cannot find identifier at path 'key1\.key2\.key4' in request data!"):
        CallbackData.get_value_from_json(json_obj, path)

    json_obj = "invalid_json"
    path = "key1.key2.key3"
    with pytest.raises(CallbackException):
        CallbackData.get_value_from_json(json_obj, path)




@patch("kairon.shared.callback.data_objects.CallbackLog.save", MagicMock())
def test_create_callback_log_success():
    data = {
        "name": "test_action",
        "bot": "test_bot",
        "identifier": uuid7().hex,
        "channel": "channel",
        "pyscript_code": "print('Hello, World!')",
        "sender_id": "sender_123",
        "log": "log data",
        "request_data": {},
        "metadata": {},
        "callback_url": "http://example.com",
        "callback_source": "source"
    }
    result = CallbackLog.create_success_entry(**data)
    assert result["callback_name"] == data["name"]
    assert result["status"] == CallbackRecordStatusType.SUCCESS.value


@patch("kairon.shared.callback.data_objects.CallbackLog.save", MagicMock())
def test_create_callback_log_failure():
    data = {
        "name": "test_action",
        "bot": "test_bot",
        "identifier": uuid7().hex,
        "channel": "channel",
        "pyscript_code": "print('Hello, World!')",
        "sender_id": "sender_123",
        "error_log": "error log data",
        "request_data": {},
        "metadata": {},
        "callback_url": "http://example.com",
        "callback_source": "source"
    }
    result = CallbackLog.create_failure_entry(**data)
    assert result["callback_name"] == data["name"]
    assert result["status"] == CallbackRecordStatusType.FAILED.value



def test_validate_entry():
    # Arrange
    mock_token = "mock_token"
    mock_identifier = "mock_identifier"
    mock_request_body = {"key": "value"}

    with patch('kairon.shared.callback.data_objects.check_nonempty_string'), \
         patch.object(CallbackConfig, 'verify_auth_token') as mock_verify_auth_token, \
         patch.object(CallbackData, 'get_value_from_json') as mock_get_value_from_json, \
         patch('kairon.shared.callback.data_objects.CallbackData.objects') as mock_objects, \
         patch('kairon.shared.callback.data_objects.time.time') as mock_time:

        mock_config_entry = MagicMock()
        mock_config_entry.standalone = False
        mock_config_entry.expire_in = 0
        mock_config_entry.bot = "mock_bot"
        mock_config_entry.to_mongo().to_dict.return_value = {"config": "entry"}

        mock_record = MagicMock()
        mock_record.is_valid = True
        mock_record.timestamp = 0
        mock_mongo = MagicMock()
        mock_mongo.to_dict.return_value = {"record": "entry"}
        mock_record.to_mongo.return_value = mock_mongo

        mock_verify_auth_token.return_value = mock_config_entry
        mock_get_value_from_json.return_value = mock_identifier
        mock_objects.first.return_value = mock_record
        mock_time.return_value = 0

        # Act
        result = CallbackData.validate_entry(mock_token, mock_identifier, mock_request_body)

        # Assert
        assert result[1] == {"config": "entry"}


@patch("kairon.shared.callback.data_objects.CallbackConfig.verify_auth_token")
def test_validate_callback_data(mock_verify_auth_token):
    # Create a mock config_entry object
    mock_config_entry = MagicMock()
    mock_config_entry.standalone = False
    mock_config_entry.expire_in = 0
    mock_config_entry.bot = "6697add6b8e47524eb983373"
    mock_config_entry.to_mongo().to_dict.return_value = {"config": "entry"}

    mock_verify_auth_token.return_value = mock_config_entry

    with patch("kairon.Utility.is_exist", return_value=True):
        result = CallbackData.validate_entry("VQEBBAcPVwVeD18HB1IBUVNeVVsLUgBUBABZV1JSBFM=", "019107c7570577a6b0f279b4038c4a8f", {})
        print(result)
        assert result == ({'action_name': 'callback_action1', 'callback_name': 'callback_script2', 'bot': '6697add6b8e47524eb983373', 'sender_id': '5489844732', 'channel': 'telegram', 'metadata': {'happy': 'i am happy : )'}, 'identifier': '019107c7570577a6b0f279b4038c4a8f', 'callback_url': 'http://localhost:5059/callback/d/01916946f81c7eba899dd82b45350784/VQEBBAcPVwVeD18HB1IBUVNeVVsLUgBUBABZV1JSBFM=', 'execution_mode': 'sync', 'state': 0, 'is_valid': True}, {'config': 'entry'})

        mock_verify_auth_token.assert_called_once_with("VQEBBAcPVwVeD18HB1IBUVNeVVsLUgBUBABZV1JSBFM=")


@patch("kairon.shared.callback.data_objects.CallbackData.objects")
def test_validate_callback_data_invalid(mock_objects):
    mock_objects.return_value.first.return_value = None
    with pytest.raises(AppException):
        CallbackData.validate_entry("VQEBBAcPVwVeD18HB1IBUVNeVVsLUgBUBABZV1JSBFM=", "test_name", {})

@pytest.mark.asyncio
async def test_handle_whatsapp():
    config = MagicMock()
    with patch('kairon.chat.handlers.channels.whatsapp.Whatsapp.send_message_to_user', new_callable=AsyncMock) as mock_send_message:
        await ChannelMessageDispatcher.handle_whatsapp('bot', config, 'sender', 'message')
        mock_send_message.assert_called_once_with('message', 'sender')


@pytest.mark.asyncio
async def test_handle_telegram_text_message():
    config = {'access_token': '270485614:AAHfiqksKZ8WmR2zSjiQ7_v4TMAKdiHm9T0'}
    with patch('kairon.chat.handlers.channels.telegram.TelegramOutput.send_text_message', new_callable=AsyncMock) as mock_send_message:
        await ChannelMessageDispatcher.handle_telegram('bot', config, 'sender', 'text message')
        mock_send_message.assert_called_once_with('sender', 'text message')

@pytest.mark.asyncio
async def test_handle_telegram_custom_json():
    config = {'access_token': '270485614:AAHfiqksKZ8WmR2zSjiQ7_v4TMAKdiHm9T0'}
    with patch('kairon.chat.handlers.channels.telegram.TelegramOutput.send_custom_json', new_callable=AsyncMock) as mock_send_custom_json:
        await ChannelMessageDispatcher.handle_telegram('bot', config, 'sender', {'key': 'value'})
        mock_send_custom_json.assert_called_once_with('sender', {'key': 'value'})

@pytest.mark.asyncio
async def test_handle_facebook_text_message():
    config = {'page_access_token': 'dummy_token'}
    with patch('kairon.chat.handlers.channels.messenger.MessengerBot.send_text_message', new_callable=AsyncMock) as mock_send_message:
        await ChannelMessageDispatcher.handle_facebook('bot', config, 'sender', 'text message')
        mock_send_message.assert_called_once_with('sender', 'text message')

@pytest.mark.asyncio
async def test_handle_instagram_text_message():
    config = {'page_access_token': 'dummy_token'}
    with patch('kairon.chat.handlers.channels.messenger.MessengerBot.send_text_message', new_callable=AsyncMock) as mock_send_message:
        await ChannelMessageDispatcher.handle_instagram('bot', config, 'sender', 'text message')
        mock_send_message.assert_called_once_with('sender', 'text message')

@pytest.mark.asyncio
async def test_handle_default():
    with patch('uuid6.uuid7') as mock_uuid, patch('time.time') as mock_time, patch('kairon.shared.chat.broadcast.processor.MessageBroadcastProcessor.get_db_client', new_callable=MagicMock) as mock_db_client:
        mock_uuid.return_value.hex = 'mock_uuid'
        mock_time.return_value = 1234567890
        mock_collection = MagicMock()
        mock_db_client.return_value = mock_collection

        await ChannelMessageDispatcher.handle_default('bot', None, 'sender', 'message')
        mock_collection.insert_one.assert_called_once()

@pytest.mark.asyncio
@patch('kairon.async_callback.channel_message_dispacher.ChannelMessageDispatcher.handle_whatsapp')
@patch('kairon.async_callback.channel_message_dispacher.ChannelMessageDispatcher.handle_telegram')
@patch('kairon.async_callback.channel_message_dispacher.ChannelMessageDispatcher.handle_facebook')
@patch('kairon.async_callback.channel_message_dispacher.ChannelMessageDispatcher.handle_instagram')
@patch('kairon.async_callback.channel_message_dispacher.ChannelMessageDispatcher.handle_default')
@patch('kairon.async_callback.channel_message_dispacher.ChatDataProcessor.get_channel_config')
@patch('kairon.async_callback.channel_message_dispacher.MessageBroadcastProcessor.get_db_client')
async def test_dispatch_message_channel(mock_get_db_client, mock_get_channel_config, mock_handle_default, mock_handle_instagram, mock_handle_facebook, mock_handle_telegram, mock_handle_whatsapp):
    bot = 'Test bot'
    sender = 'Test sender'
    message = 'Test message'
    channel = 'whatsapp'
    mock_get_channel_config.return_value = {'config': 'Test config'}
    mock_db_collection = MagicMock()
    mock_get_db_client.return_value = mock_db_collection

    await ChannelMessageDispatcher.dispatch_message(bot, sender, message, channel)

    mock_handle_whatsapp.assert_called_once_with(bot, mock_get_channel_config.return_value['config'], sender, message)
    mock_get_db_client.assert_called_once_with(bot)
    mock_db_collection.insert_one.assert_called_once()

@pytest.mark.asyncio
async def test_dispatch_message_unknown_channel():
    bot = 'bot'
    sender = 'sender'
    message = 'message'
    channel = 'unknown_channel'

    with patch('kairon.shared.chat.processor.ChatDataProcessor.get_channel_config', return_value={'config': {}}), \
         patch('kairon.shared.chat.broadcast.processor.MessageBroadcastProcessor.get_db_client') as mock_db_client, \
         patch('uuid6.uuid7') as mock_uuid, patch('time.time') as mock_time:

        mock_uuid.return_value.hex = 'mock_uuid'
        mock_time.return_value = 1234567890
        mock_collection = MagicMock()
        mock_db_client.return_value = mock_collection

        await ChannelMessageDispatcher.dispatch_message(bot, sender, message, channel)

        mock_collection.insert_one.assert_called_once()


@pytest.mark.asyncio
@patch('kairon.chat.handlers.channels.clients.whatsapp.cloud.WhatsappCloud.send')
async def test_send_message_to_user(mock_send):
    whatsapp = Whatsapp({'bsp_type': 'meta', 'phone_number_id': '1234'})
    message = 'Hello, World!'
    recipient_id = 'user1'
    await whatsapp.send_message_to_user(message, recipient_id)
    mock_send.assert_called_once_with({'body': 'Hello, World!', 'preview_url': True}, 'user1', 'text')
    message = {
        "data": [
            {
                "type": "button",
                "value": "/greet",
                "id": "btn_end",
                "children": [{"text": "hello world"}],
            }
        ],
        "type": "button",
    }
    await whatsapp.send_message_to_user(message, recipient_id)
    mock_send.assert_called_with({'type': 'button', 'body': {'text': 'Please select from quick buttons:'},
                                  'action': {'buttons': [{'type': 'reply', 'reply': {'id': '/greet', 'title':
                                      'hello world'}}]}}, 'user1', 'interactive')


from kairon.async_callback.processor import CallbackProcessor


@patch('kairon.async_callback.processor.CallbackUtility')
@patch('kairon.async_callback.processor.Utility')
def test_run_pyscript(mock_utility, mock_callback_utility):
    mock_utility.environment = {'async_callback_action': {'pyscript': {'trigger_task': False}}}
    resp = {
        "statusCode": 200,
        "statusDescription": "200 OK",
        "isBase64Encoded": False,
        "headers": {
            "Content-Type": "text/html; charset=utf-8"
        },
        "body": {'bot_response': 'Test response'}
    }
    mock_callback_utility.pyscript_handler.return_value = resp
    script = 'print("Hello, World!")'
    predefined_objects = {'bot_response': 'Test response'}

    result = CallbackProcessor.run_pyscript(script, predefined_objects)
    assert result == {'bot_response': 'Test response'}

@patch('kairon.async_callback.processor.CloudUtility.lambda_execution_failed')
@patch('kairon.async_callback.processor.CloudUtility.trigger_lambda')
@patch('kairon.async_callback.processor.Utility')
def test_run_pyscript_with_lambda(mock_utility, mock_trigger_lambda, mock_lambda_execution_failed):
    mock_utility.environment = {'async_callback_action': {'pyscript': {'trigger_task': True}}}

    lambda_response = {
        "Payload": {
            "body": {'bot_response': 'Lambda test response'},
            "errorMessage": None
        }
    }
    mock_trigger_lambda.return_value = lambda_response
    mock_lambda_execution_failed.return_value = False

    script = 'print("Hello, Lambda!")'
    predefined_objects = {'bot_response': 'Lambda test response'}

    result = CallbackProcessor.run_pyscript(script, predefined_objects)

    assert result == {'bot_response': 'Lambda test response'}
    mock_trigger_lambda.assert_called_once()
    mock_lambda_execution_failed.assert_called_once()


@patch('kairon.async_callback.processor.CloudUtility.lambda_execution_failed')
@patch('kairon.async_callback.processor.CloudUtility.trigger_lambda')
@patch('kairon.async_callback.processor.Utility')
def test_run_pyscript_with_lambda_failure(mock_utility, mock_trigger_lambda, mock_lambda_execution_failed):
    mock_utility.environment = {'async_callback_action': {'pyscript': {'trigger_task': True}}}
    lambda_response = {
        "Payload": {
            "body": None,
            "errorMessage": "Lambda execution failed!"
        }
    }
    mock_trigger_lambda.return_value = lambda_response
    mock_lambda_execution_failed.return_value = False

    script = 'print("Error Case")'
    predefined_objects = {}

    with pytest.raises(AppException, match="Lambda execution failed!"):
        CallbackProcessor.run_pyscript(script, predefined_objects)

    mock_trigger_lambda.assert_called_once()
    mock_lambda_execution_failed.assert_called_once()

@patch('kairon.async_callback.processor.CallbackUtility.pyscript_handler')
@patch('kairon.async_callback.processor.Utility')
def test_run_pyscript_fallback_server_failure(mock_utility, mock_pyscript_handler):
    mock_utility.environment = {'async_callback_action': {'pyscript': {'trigger_task': False}}}
    mock_pyscript_handler.return_value = {
        "statusCode": 500,  # Failure case
        "body": "Internal Server Error"
    }

    script = 'print("This should fail")'
    predefined_objects = {}

    with pytest.raises(AppException, match="Internal Server Error"):
        CallbackProcessor.run_pyscript(script, predefined_objects)
    mock_pyscript_handler.assert_called_once()

import asyncio

from unittest.mock import AsyncMock, MagicMock, patch
from concurrent.futures import ThreadPoolExecutor

@pytest.fixture
def mock_callback():
    return AsyncMock()

@pytest.fixture
def mock_predefined_objects():
    return {"key": "value"}

@pytest.fixture
def mock_script():
    return "print('Hello, World!')"

@pytest.fixture
def mock_executor():
    with patch('kairon.async_callback.processor.async_task_executor', ThreadPoolExecutor(max_workers=1)) as mock_exec:
        yield mock_exec

@pytest.mark.asyncio
async def test_run_pyscript_async_success(mock_script, mock_predefined_objects, mock_callback, mock_executor):
    with patch('kairon.async_callback.processor.CallbackProcessor.run_pyscript', return_value="execution_result"):
        CallbackProcessor.run_pyscript_async(mock_script, mock_predefined_objects, mock_callback)
        await asyncio.sleep(0.1)

        mock_callback.assert_called_once_with({'result': 'execution_result'})

@pytest.mark.asyncio
async def test_run_pyscript_async_exception(mock_script, mock_predefined_objects, mock_callback, mock_executor):
    with patch('kairon.async_callback.processor.CallbackProcessor.run_pyscript', side_effect=AppException("execution_error")):
        CallbackProcessor.run_pyscript_async(mock_script, mock_predefined_objects, mock_callback)
        await asyncio.sleep(0.1)

        mock_callback.assert_called_once_with({'error': 'execution_error'})

@pytest.mark.asyncio
async def test_run_pyscript_async_submit_exception(mock_script, mock_predefined_objects, mock_callback, mock_executor):
    with patch('kairon.async_callback.processor.async_task_executor.submit', side_effect=AppException("submission_error")):
        with pytest.raises(AppException, match="Error while executing pyscript: submission_error"):
            CallbackProcessor.run_pyscript_async(mock_script, mock_predefined_objects, mock_callback)


@pytest.mark.asyncio
@patch('kairon.async_callback.processor.ChannelMessageDispatcher.dispatch_message')
@patch('kairon.async_callback.processor.CallbackLog.create_success_entry')
@patch('kairon.async_callback.processor.CallbackLog.create_failure_entry')
@patch('kairon.shared.callback.data_objects.CallbackData.update_state')
async def test_async_callback(mock_update_state, mock_failure_entry, mock_success_entry, mock_dispatch_message):
    obj = {'result': {'bot_response': 'Test result', 'dispatch_bot_response':True}}
    ent = {'action_name': 'Test action', 'bot': 'Test bot', 'identifier': 'Test identifier', 'pyscript_code': 'Test code', 'sender_id': 'Test sender', 'metadata': 'Test metadata', 'callback_url': 'Test url', 'callback_source': 'Test source'}
    cb = {'pyscript_code': 'Test code',  'name': 'Test callback script'}
    c_src = 'Test source'
    bot_id = 'Test bot'
    sid = 'Test sender'
    chnl = 'Test channel'
    rd = {'key': 'value'}

    await CallbackProcessor.async_callback(obj, ent, cb, c_src, bot_id, sid, chnl, rd)

    mock_dispatch_message.assert_called_once_with(bot_id, sid, obj['result']['bot_response'], chnl)
    mock_success_entry.assert_called_once_with(name=ent['action_name'], bot=bot_id,
                                               channel=chnl,
                                               identifier=ent['identifier'],
                                               pyscript_code=cb['name'], sender_id=sid, log=obj['result']['bot_response'], request_data=rd, metadata=ent['metadata'], callback_url=ent['callback_url'], callback_source=c_src)
    mock_failure_entry.assert_not_called()

@pytest.mark.asyncio
@patch('kairon.async_callback.processor.CallbackProcessor.async_callback', new_callable=AsyncMock)
@patch('kairon.async_callback.processor.CallbackProcessor.run_pyscript_async')
async def test_process_async_callback_request_async_triggers_callback(
    mock_run_pyscript_async,
    mock_async_callback
):
    token = "test_token"
    identifier = "test_identifier"
    request_data = {"body": {"key": "value"}}
    callback_source = "test_source"

    # Fake entry + callback returned by validate_entry
    entry = {
        "bot": "TestBot",
        "action_name": "TestAction",
        "identifier": identifier,
        "channel": "TestChannel",
        "sender_id": "TestSender",
        "metadata": "TestMetadata",
        "callback_url": "http://test.com",
    }
    callback = {
        "execution_mode": "async",
        "pyscript_code": "Test code",
    }

    with patch('kairon.async_callback.processor.CallbackData.validate_entry', return_value=(entry, callback)):

        def fake_run_pyscript_async(script, predefined_objects, callback):
            rsp = {"result": {"bot_response": "hi async", "dispatch_bot_response": True}}
            return asyncio.ensure_future(callback(rsp))

        mock_run_pyscript_async.side_effect = fake_run_pyscript_async

        from kairon.async_callback.processor import CallbackProcessor
        data, message, error_code, response_type, redirect_url, trace_id = await CallbackProcessor.process_async_callback_request(
            token, identifier, request_data, callback_source
        )

        mock_run_pyscript_async.assert_called_once()

@pytest.mark.asyncio
@patch('kairon.async_callback.processor.CallbackProcessor.run_pyscript')
@patch('kairon.async_callback.processor.CallbackProcessor.parse_pyscript_data')
@patch('kairon.async_callback.processor.ChannelMessageDispatcher.dispatch_message')
@patch('kairon.async_callback.processor.CallbackLog.create_success_entry')
@patch('kairon.async_callback.processor.CallbackLog.create_failure_entry')
@patch('kairon.shared.callback.data_objects.CallbackData.update_state')
async def test_process_async_callback_request_sync(
    mock_update_state,
    mock_failure_entry,
    mock_success_entry,
    mock_dispatch_message,
    mock_parse_pyscript_data,
    mock_run_pyscript,
):
    token = "test_token"
    identifier = "test_identifier"
    request_data = {"body": {"key": "value"}}
    callback_source = "test_source"

    entry = {
        "bot": "TestBot",
        "action_name": "TestAction",
        "identifier": identifier,
        "channel": "TestChannel",
        "sender_id": "TestSender",
        "metadata": "TestMetadata",
        "callback_url": "http://test.com",
    }
    callback = {
        "execution_mode": "sync",
        "pyscript_code": "Test code')",
    }

    with patch('kairon.async_callback.processor.CallbackData.validate_entry', return_value=(entry, callback)):

        mock_run_pyscript.return_value = {"response": "ok"}

        mock_parse_pyscript_data.return_value = ("Test Bot", {"state": "updated"}, False, True)

        data, message, error_code, response_type, redirect_url, trace_id = await CallbackProcessor.process_async_callback_request(
            token, identifier, request_data, callback_source
        )

        mock_run_pyscript.assert_called_once()
        mock_parse_pyscript_data.assert_called_once()
        mock_update_state.assert_called_once_with(entry['bot'], entry['identifier'], {"state": "updated"}, False)

        mock_dispatch_message.assert_called_once_with(entry["bot"], entry["sender_id"], "Test Bot", entry["channel"])
        mock_success_entry.assert_called_once()
        mock_failure_entry.assert_not_called()

@pytest.mark.asyncio
@patch('kairon.async_callback.processor.ChannelMessageDispatcher.dispatch_message')
@patch('kairon.async_callback.processor.CallbackLog.create_success_entry')
@patch('kairon.async_callback.processor.CallbackLog.create_failure_entry')
async def test_async_callback_fail(mock_failure_entry, mock_success_entry, mock_dispatch_message):
    obj = {'error': 'Test error'}
    ent = {'action_name': 'Test action', 'identifier': 'Test identifier', 'pyscript_code': 'Test code', 'sender_id': 'Test sender', 'metadata': 'Test metadata', 'callback_url': 'Test url', 'callback_source': 'Test source'}
    cb = {'pyscript_code': 'Test code',   'name': 'Test callback script'}
    c_src = 'Test source'
    bot_id = 'Test bot'
    sid = 'Test sender'
    chnl = 'Test channel'
    rd = {'key': 'value'}

    await CallbackProcessor.async_callback(obj, ent, cb, c_src, bot_id, sid, chnl, rd)

    mock_dispatch_message.assert_not_called()
    mock_success_entry.assert_not_called()
    mock_failure_entry.assert_called_once_with(name=ent['action_name'], bot=bot_id, identifier=ent['identifier'],
                                               channel=chnl,
                                               pyscript_code=cb['name'], sender_id=sid, error_log=f"Error while executing pyscript: {obj['error']}", request_data=rd, metadata=ent['metadata'], callback_url=ent['callback_url'], callback_source=c_src)


@pytest.mark.asyncio
@patch('kairon.async_callback.processor.CallbackLog.create_failure_entry')
async def test_async_callback_no_response_none(mock_failure_entry):
    obj = None  # Simulating a None response
    ent = {'action_name': 'Test action', 'bot': 'Test bot', 'identifier': 'Test identifier',
           'pyscript_code': 'Test code', 'sender_id': 'Test sender', 'metadata': 'Test metadata',
           'callback_url': 'Test url', 'callback_source': 'Test source'}
    cb = {'pyscript_code': 'Test code',  'name': 'Test callback script'}
    c_src = 'Test source'
    bot_id = 'Test bot'
    sid = 'Test sender'
    chnl = 'Test channel'
    rd = {'key': 'value'}

    await CallbackProcessor.async_callback(obj, ent, cb, c_src, bot_id, sid, chnl, rd)
    mock_failure_entry.assert_called_once_with(
        name=ent['action_name'], bot=bot_id, identifier=ent['identifier'],
        channel=chnl, pyscript_code=cb['name'], sender_id=sid,
        error_log="No response received from callback script",
        request_data=rd, metadata=ent['metadata'], callback_url=ent['callback_url'], callback_source=c_src
    )

@pytest.mark.asyncio
@patch('kairon.async_callback.processor.CallbackLog.create_failure_entry')
async def test_async_callback_no_response_empty_dict(mock_failure_entry):
    obj = {}  # Simulating an empty dictionary response
    ent = {'action_name': 'Test action', 'bot': 'Test bot', 'identifier': 'Test identifier', 'pyscript_code': 'Test code', 'sender_id': 'Test sender', 'metadata': 'Test metadata', 'callback_url': 'Test url', 'callback_source': 'Test source'}
    cb = {'pyscript_code': 'Test code',   'name': 'Test callback script'}
    c_src = 'Test source'
    bot_id = 'Test bot'
    sid = 'Test sender'
    chnl = 'Test channel'
    rd = {'key': 'value'}

    await CallbackProcessor.async_callback(obj, ent, cb, c_src, bot_id, sid, chnl, rd)
    mock_failure_entry.assert_called_once_with(
        name=ent['action_name'], bot=bot_id, identifier=ent['identifier'],
        channel=chnl, pyscript_code=cb['name'], sender_id=sid,
        error_log="No response received from callback script",
        request_data=rd, metadata=ent['metadata'], callback_url=ent['callback_url'], callback_source=c_src
    )

def test_resolve_redirect_url_with_value():
    redirect = {
        "type": ActionParameterType.value.value,
        "value": "https://www.nimblework.com/login/"
    }

    result = CallbackUtility.resolve_redirect_url(redirect, {})

    assert result == "https://www.nimblework.com/login/"


def test_resolve_redirect_url_with_slot_from_metadata():
    redirect = {
        "type": ActionParameterType.slot.value,
        "value": "redirect_url"
    }

    metadata = {
        "redirect_url": "https://www.nimblework.com/login/",
        "bot": "test_bot"
    }

    result = CallbackUtility.resolve_redirect_url(redirect, metadata)

    assert result == "https://www.nimblework.com/login/"


def test_resolve_redirect_url_with_multiple_slot_values():
    redirect = {
        "type": ActionParameterType.slot.value,
        "value": "redirect_url"
    }

    metadata = {
        "name": "Harshada",
        "redirect_url": "https://www.nimblework.com/login/",
        "bot": "test_bot"
    }

    result = CallbackUtility.resolve_redirect_url(redirect, metadata)

    assert result == "https://www.nimblework.com/login/"

def test_resolve_redirect_url_missing_slot_value():
    redirect = {
        "type": ActionParameterType.slot.value,
        "value": "redirect_url"
    }

    metadata = {
        "name": "Harshada",
        "bot": "test_bot"
    }

    with pytest.raises(AppException, match="Redirect URL could not be resolved!"):
        CallbackUtility.resolve_redirect_url(redirect, metadata)

def test_resolve_redirect_url_invalid_type():
    redirect = {
        "type": "invalid",
        "value": "https://www.nimblework.com/login/"
    }

    with pytest.raises(AppException, match="Invalid redirect type!"):
        CallbackUtility.resolve_redirect_url(redirect, {})

def test_validate_redirect_config_disabled():
    validate_redirect_config(
        execution_mode="async",
        standalone=False,
        redirect_enabled=False,
        redirect=None
    )

def test_validate_redirect_config_value_success():
    validate_redirect_config(
        execution_mode="sync",
        standalone=False,
        redirect_enabled=True,
        redirect={
            "type": "value",
            "value": "https://example.com"
        }
    )

def test_validate_redirect_config_slot_success():
    validate_redirect_config(
        execution_mode="sync",
        standalone=False,
        redirect_enabled=True,
        redirect={
            "type": "slot",
            "value": "redirect_url"
        }
    )

def test_validate_redirect_config_standalone():
    with pytest.raises(
        AppException,
        match="Redirect is not supported for standalone callbacks!"
    ):
        validate_redirect_config(
            execution_mode="sync",
            standalone=True,
            redirect_enabled=True,
            redirect={
                "type": "slot",
                "value": "redirect_url"
            }
        )

def test_validate_redirect_config_async():
    with pytest.raises(
        AppException,
        match="Redirect is not supported for async callbacks!"
    ):
        validate_redirect_config(
            execution_mode="async",
            standalone=False,
            redirect_enabled=True,
            redirect={
                "type": "slot",
                "value": "redirect_url"
            }
        )

def test_validate_redirect_config_invalid_type():
    with pytest.raises(AppException, match="Invalid redirect type!"):
        validate_redirect_config(
            execution_mode="sync",
            standalone=False,
            redirect_enabled=True,
            redirect={
                "type": "invalid_type",
                "value": "redirect_url"
            }
        )

def test_validate_redirect_config_missing_redirect():
    with pytest.raises(
        AppException,
        match="Redirect configuration is required!"
    ):
        validate_redirect_config(
            execution_mode="sync",
            standalone=False,
            redirect_enabled=True,
            redirect=None
        )

def test_validate_redirect_config_missing_value():
    with pytest.raises(
        AppException,
        match="Only redirect_url slot is supported for redirect!"
    ):
        validate_redirect_config(
            execution_mode="sync",
            standalone=False,
            redirect_enabled=True,
            redirect={
                "type": "slot"
            }
        )

def test_resolve_redirect_url_invalid_scheme():
    redirect = {
        "type": ActionParameterType.value.value,
        "value": "ftp://example.com"
    }

    with pytest.raises(AppException, match="Invalid redirect URL!"):
        CallbackUtility.resolve_redirect_url(redirect, {})

def test_resolve_redirect_url_slot_invalid_scheme():
    redirect = {
        "type": ActionParameterType.slot.value,
        "value": "redirect_url"
    }

    metadata = {
        "redirect_url": "ftp://example.com",
        "bot": "test_bot"
    }

    with pytest.raises(AppException, match="Invalid redirect URL!"):
        CallbackUtility.resolve_redirect_url(redirect, metadata)

#not needed already covered in other tests
# @patch('kairon.shared.callback.data_objects.CallbackConfig.objects')
# @patch('kairon.shared.callback.data_objects.xor_decrypt_secret')
# @patch('kairon.shared.callback.data_objects.decrypt_secret')
# def test_verify_auth_token(mock_decrypt_secret, mock_xor_decrypt_secret, mock_objects):
#     # Mock the CallbackConfig objects
#     mock_config = MagicMock()
#     mock_config.bot = "test_bot"
#     mock_config.name = "test_name"
#     mock_config.validation_secret = encrypt_secret("test_secret")
#
#     # Use the same mock_config for both the first() and objects.first() calls
#     mock_objects.first.return_value = mock_config
#     mock_objects.return_value.first.return_value = mock_config
#
#     # Mock the decrypt_secret and xor_decrypt_secret functions
#     mock_decrypt_secret.return_value = json.dumps({
#         "bot": "test_bot",
#         "callback_name": "test_name",
#         "validation_secret": "test_secret"
#     })
#     mock_xor_decrypt_secret.return_value = "test_key"
#
#     # Test with valid token
#     token = "valid_token"
#     result = CallbackConfig.verify_auth_token(token)
#     assert result == mock_config, "Expected the returned config to be the mock config"


def test_verify_auth_token_invalid():
    token = "VABBBAcPVwVeD18HB1IBUVNeVVsLUgBUBABZV1JSBFM="
    with pytest.raises(AppException, match="Invalid token!"):
        CallbackConfig.verify_auth_token(token)


@pytest.mark.asyncio
async def test_shutdown_calls_executor_shutdown_and_disconnect():
    from kairon.async_callback.main import shutdown
    mock_app = MagicMock()
    with patch('kairon.async_callback.processor.async_task_executor') as mock_executor, \
         patch('kairon.async_callback.main.disconnect') as mock_disconnect:
        await shutdown(mock_app)
        mock_executor.shutdown.assert_called_once_with(wait=False)
        mock_disconnect.assert_called_once()

@pytest.mark.asyncio
@patch('kairon.async_callback.processor.ActionUtility.trigger_action_failure_mail')
@patch('kairon.async_callback.processor.CallbackLog.create_failure_entry')
@patch('kairon.async_callback.processor.CallbackProcessor.run_pyscript',
       side_effect=AppException("Error while executing pyscript: Error on Line 2: boom"))
@patch('kairon.async_callback.processor.CallbackData.validate_entry')
async def test_process_async_callback_request_sync_failure_generic_message_and_full_log(
        mock_validate, mock_run, mock_failure_entry, mock_mail):
    entry = {"bot": "b", "identifier": "i", "action_name": "a", "channel": "c",
             "sender_id": "s", "metadata": {}, "callback_url": "u"}
    callback = {"execution_mode": "sync", "pyscript_code": "x", "name": "cb"}
    mock_validate.return_value = (entry, callback)

    data, message, error_code, _, redirect_url, trace_id= await CallbackProcessor.process_async_callback_request(
        "token", "i", {"body": {}}, "src")

    assert data is None
    assert error_code == 400
    assert message == "Callback script execution failed. Check callback logs for details."
    assert redirect_url is None
    assert mock_failure_entry.call_args.kwargs["error_log"] == \
        "Error while executing pyscript: Error on Line 2: boom"
    mock_mail.assert_called_once()

def test_bind_uses_bound_bot_when_not_passed():
    from kairon.async_callback.utils import _bind
    fn = MagicMock(return_value="ok")
    wrapped = _bind(fn, bot="test_bot")

    assert wrapped(status=True) == "ok"
    fn.assert_called_once_with(status=True, bot="test_bot")


def test_bind_allows_same_bot_override():
    from kairon.async_callback.utils import _bind
    fn = MagicMock(return_value="ok")
    wrapped = _bind(fn, bot="test_bot")

    assert wrapped(bot="test_bot", status=True) == "ok"
    fn.assert_called_once_with(status=True, bot="test_bot")


def test_bind_rejects_different_bot():
    from kairon.async_callback.utils import _bind
    fn = MagicMock()
    wrapped = _bind(fn, bot="test_bot")

    with pytest.raises(AppException, match="'bot' cannot be overridden in callback scripts"):
        wrapped(bot="other_bot")
    fn.assert_not_called()

def test_add_callback_creates_audit_log():
    AuditLogData.objects(entity="CallbackConfig").delete()
    bot_id = str(ObjectId())
    request_data = {
        "name": "audit_cb_add",
        "pyscript_code": "bot_response = 123",
        "execution_mode": "async",
        "expire_in": 30,
        "shorten_token": False,
        "standalone": False,
        "standalone_id_path": ""
    }
    MongoProcessor().add_callback(request_data=request_data, bot=bot_id, user="creator1@demo.com")
    result = AuditLogData.objects(entity="CallbackConfig", action=AuditlogActions.SAVE.value, user="creator1@demo.com")
    assert result.count() == 1
    assert result.first().data['name'] == request_data['name']

def test_edit_callback_creates_audit_log():
    AuditLogData.objects(entity="CallbackConfig").delete()
    bot_id = str(ObjectId())
    request_data = {
        "name": "audit_cb_edit",
        "pyscript_code": "bot_response = 456",
        "execution_mode": "async",
        "expire_in": 30,
        "shorten_token": False,
        "standalone": False,
        "standalone_id_path": ""
    }
    MongoProcessor().add_callback(request_data=request_data, bot=bot_id, user="creator2@demo.com")
    result = AuditLogData.objects(entity="CallbackConfig", action=AuditlogActions.SAVE.value, user="creator2@demo.com")
    assert result.count() == 1
    new_request_data = {
        "name": "audit_cb_edit",
        "pyscript_code": "bot_response = 654",
        "execution_mode": "sync",
        "expire_in": 60,
        "shorten_token": False,
        "standalone": False,
        "standalone_id_path": ""
    }
    MongoProcessor().edit_callback(request_data=new_request_data, bot=bot_id, user="creator2@demo.com")
    result = AuditLogData.objects(entity="CallbackConfig", action=AuditlogActions.UPDATE.value, user="creator2@demo.com")
    assert result.count() == 1
    assert result.first().data['pyscript_code'] == new_request_data['pyscript_code']

def test_delete_callback_creates_audit_log():
    AuditLogData.objects(entity="CallbackConfig").delete()
    bot_id = str(ObjectId())
    request_data = {
        "name": "audit_cb_delete",
        "pyscript_code": "bot_response = 661",
        "execution_mode": "async",
        "expire_in": 30,
        "shorten_token": False,
        "standalone": False,
        "standalone_id_path": ""
    }
    MongoProcessor().add_callback(request_data=request_data, bot=bot_id, user="creator3@demo.com")
    result = AuditLogData.objects(entity="CallbackConfig", action=AuditlogActions.SAVE.value, user="creator3@demo.com")
    assert result.count() == 1
    MongoProcessor().delete_callback(bot=bot_id, name=str(request_data['name']), user="creator3@demo.com")
    result = AuditLogData.objects(entity="CallbackConfig", action=AuditlogActions.DELETE.value, user="creator3@demo.com")
    assert result.count() == 1

def test_edit_callback_with_user_none_creates_audit_log():
    AuditLogData.objects(entity="CallbackConfig").delete()
    bot_id = str(ObjectId())
    request_data = {
        "name": "audit_cb_edit_user_none",
        "pyscript_code": "bot_response = 119",
        "execution_mode": "async",
        "expire_in": 30,
        "shorten_token": False,
        "standalone": False,
        "standalone_id_path": ""
    }
    MongoProcessor().add_callback(request_data=request_data, bot=bot_id, user="creator4@demo.com")
    result = AuditLogData.objects(entity="CallbackConfig", action=AuditlogActions.SAVE.value, user="creator4@demo.com")
    assert result.count() == 1
    assert result.first().data['pyscript_code'] == request_data['pyscript_code']
    new_request_data = {
        "name": "audit_cb_edit_user_none",
        "pyscript_code": "bot_response = 120",
        "execution_mode": "async",
        "expire_in": 60,
        "shorten_token": False,
        "standalone": False,
        "standalone_id_path": ""
    }
    MongoProcessor().edit_callback(request_data=new_request_data, bot=bot_id, user=None)
    result = AuditLogData.objects(entity="CallbackConfig", action=AuditlogActions.UPDATE.value, user=None)
    assert result.count() == 0
    result = AuditLogData.objects(entity="CallbackConfig", action=AuditlogActions.UPDATE.value, user="creator4@demo.com")
    assert result.count() == 1
    assert result.first().data['pyscript_code'] == new_request_data['pyscript_code']

def test_audit_log_insert_and_update_edge_case_bugs():
    #Insert with empty list
    AuditLogData.objects(entity="CallbackConfig").delete()
    result = CallbackConfig.insert([])
    assert result == []
    assert AuditLogData.objects(entity="CallbackConfig", action=AuditlogActions.BULK_INSERT.value).count() == 0

    #Insert single document
    bot_id = str(ObjectId())
    doc = CallbackConfig(bot=bot_id, name="single_insert_cb", pyscript_code="bot_response = 5451",
                         validation_secret="sec", execution_mode="async", user="creator@demo.com")
    inserted_document = CallbackConfig.insert(doc)
    assert inserted_document is not None
    assert AuditLogData.objects(entity="CallbackConfig", action=AuditlogActions.BULK_INSERT.value,
                          user="creator@demo.com", attributes__value=bot_id).count() == 1

    #Update with user= kwarg
    inserted_document.update(set__pyscript_code="bot_response = 2", user="updater@demo.com")
    assert AuditLogData.objects(entity="CallbackConfig", action=AuditlogActions.UPDATE.value,
                                user="updater@demo.com", attributes__value=bot_id).count() == 1

@pytest.mark.parametrize("name", ["get_decision", "get_completion", "get_transcription", "set_store_branch_status"])
def test_execute_script_binds_bot_for_helpers(name):
    from kairon.async_callback.utils import CallbackScriptUtility

    with patch("kairon.async_callback.utils.ActorOrchestrator.run") as mock_run, \
         patch.object(CallbackScriptUtility, name, return_value="ok") as mock_fn:
        CallbackUtility.execute_script("pass", {"bot": "test_bot"})
        bound = mock_run.call_args.kwargs["predefined_objects"][name]

        assert bound(x=1) == "ok"
        assert mock_fn.call_args.kwargs["bot"] == "test_bot"

        with pytest.raises(AppException, match="'bot' cannot be overridden"):
            bound(bot="other_bot")

def test_get_auth_token_does_not_create_audit_log_and_redacts_secrets():
    bot_id = str(ObjectId())
    user_email = "auth_token_user@demo.com"
    request_data = {
        "name": "audit_cb_auth_token_redaction",
        "pyscript_code": "bot_response = 'i am redacted'",
        "execution_mode": "async",
        "expire_in": 60,
        "shorten_token": True,
        "standalone": False,
        "standalone_id_path": ""
    }
    MongoProcessor().add_callback(request_data=request_data, bot=bot_id, user=user_email)
    result = AuditLogData.objects(entity="CallbackConfig", attributes__value=bot_id, user=user_email)
    assert result.count() == 1
    audit_data = result.first().data
    for field in ('validation_secret', 'token_hash', 'token_value'):
        assert field not in audit_data
    CallbackConfig.get_auth_token(bot_id, str(request_data["name"]))
    CallbackConfig.get_auth_token(bot_id, str(request_data["name"]))
    CallbackConfig.get_auth_token(bot_id, str(request_data["name"]))
    assert AuditLogData.objects(entity="CallbackConfig", attributes__value=bot_id, user=user_email,
                                action=AuditlogActions.UPDATE.value).count() == 0

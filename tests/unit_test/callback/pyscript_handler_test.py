import io
import os
import re
import textwrap
import uuid
import json
from calendar import timegm
from datetime import datetime, timezone, date
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from unittest.mock import patch, MagicMock
import requests

import pickle
import pytest
import pytz
import responses
from apscheduler.triggers.date import DateTrigger
from apscheduler.util import obj_to_ref
from bson import ObjectId
from dateutil.parser import isoparse
from mongoengine import connect, DoesNotExist
from pymongo import MongoClient

from kairon import Utility
from kairon.events.executors.factory import ExecutorFactory
from kairon.exceptions import AppException
from kairon.shared.pyscript import analytics_worker
from kairon.shared.actions.data_objects import EmailActionConfig, ActionServerLogs
from kairon.shared.actions.utils import ActionUtility
from kairon.shared.callback.data_objects import CallbackConfig, encrypt_secret
from kairon.shared.chat.data_objects import Channels
from kairon.shared.chat.user_media import UserMedia
from kairon.shared.cognition.data_objects import AnalyticsCollectionData
from kairon.shared.data.data_objects import BotSettings, UserMediaData
from kairon.shared.pyscript.callback_pyscript_utils import CallbackScriptUtility
from kairon.shared.pyscript.shared_pyscript_utils import PyscriptSharedUtility


os.environ["system_file"] = "./tests/testing_data/system.yaml"
Utility.load_environment()
connect(**Utility.mongoengine_connection(Utility.environment['database']["url"]))

from kairon.async_callback.utils import CallbackUtility


def test_lambda_handler_with_simple_pyscript():
    source_code = '''
    from datetime import datetime, timedelta

    # Calculate the job trigger time 5 minutes from now
    trigger_time1 = datetime.utcnow() + timedelta(minutes=30)
    trigger_time2 = datetime.utcnow() + timedelta(minutes=2)

    id = generate_id()

    # Function to add the scheduled job (with the adjusted trigger time)
    # add_schedule_job('mng2', trigger_time1, {'user_rajan': 'test rajan sep 12'}, 'UTC', id, kwargs={'task_type': 'Callback'})
    # add_schedule_job('del_job1', trigger_time2, {'event_id': id}, 'UTC', kwargs={'task_type': 'Callback'})

    add_schedule_job('mng2', trigger_time1, {'user_rajan': 'test rajan sep 12'}, 'UTC', id)
    add_schedule_job('del_job1', trigger_time2, {'event_id': id}, 'UTC')
    '''
    source_code = '''
    bot_response = "This is testing pyscript"
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': '6744733ec16e7cda801e9783', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    assert data['body']['bot_response'] == 'This is testing pyscript'
    assert data == {
        'statusCode': 200,
        'statusDescription': '200 OK',
        'isBase64Encoded': False,
        'headers': {'Content-Type': 'application/json; charset=utf-8'},
        'body': {
            'bot': '6744733ec16e7cda801e9783',
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg',
            'bot_response': 'This is testing pyscript'
        }
    }


def test_lambda_handler_without_predefined_objects():
    source_code = '''
    bot_response = "This is testing pyscript without predefined objects"
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code}
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    assert data['body']['bot_response'] == "This is testing pyscript without predefined objects"
    assert data == {
        'statusCode': 200,
        'statusDescription': '200 OK',
        'isBase64Encoded': False,
        'headers': {'Content-Type': 'application/json; charset=utf-8'},
        'body': {'bot_response': 'This is testing pyscript without predefined objects'}
    }


def test_lambda_handler_with_invalid_import():
    source_code = '''
    import numpy as np
    bot_response = "This is testing pyscript"
    '''
    source_code = textwrap.dedent(source_code)

    event = {
        'source_code': source_code,
        'predefined_objects': {
            'bot': '6744733ec16e7cda801e9783',
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg'
        }
    }

    data = CallbackUtility.pyscript_handler(event, None)

    assert data['statusCode'] == 422
    assert data['statusDescription'] == '200 OK'
    assert data['isBase64Encoded'] is False
    assert data['headers'] == {
        'Content-Type': 'application/json; charset=utf-8'
    }

    body = data['body']

    assert "import of 'numpy' is unauthorized" in body
    assert "Script execution error:" in body
    assert "Error on Line 2:" in body
    assert "Code: import numpy as np" in body



def test_lambda_handler_list_of_event_data():
    source_code = '''
    bot_response = "This is testing pyscript for list of event data"
    '''
    source_code = textwrap.dedent(source_code)
    event = [
        {"name": "SOURCE_CODE", "value": source_code},
        {"name": "PREDEFINED_OBJECTS", "value": {
            'bot': '6744733ec16e7cda801e9783', 'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg'
        }}
    ]
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    assert data['body']["bot_response"] == "This is testing pyscript for list of event data"
    assert data == {
        'statusCode': 200,
        'statusDescription': '200 OK',
        'isBase64Encoded': False,
        'headers': {'Content-Type': 'application/json; charset=utf-8'},
        'body': {
            'bot': '6744733ec16e7cda801e9783',
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg',
            'bot_response': 'This is testing pyscript for list of event data'
        }
    }


def test_lambda_handler_with_datetime_in_event_data():
    from datetime import datetime

    source_code = '''
    bot_response = "This is testing pyscript with datetime in event data"
    '''
    source_code = textwrap.dedent(source_code)
    event = [
        {"name": "SOURCE_CODE", "value": source_code},
        {"name": "PREDEFINED_OBJECTS", "value": {
            'bot': '6744733ec16e7cda801e9783',
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg',
            'timestamp': datetime(2024, 2, 1, 15, 30, 0)
        }}
    ]
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    assert data['body']["bot_response"] == "This is testing pyscript with datetime in event data"
    assert data == {
        'statusCode': 200,
        'statusDescription': '200 OK',
        'isBase64Encoded': False,
        'headers': {'Content-Type': 'application/json; charset=utf-8'},
        'body': {
            'bot': '6744733ec16e7cda801e9783',
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg',
            'timestamp': '02/01/2024, 15:30:00',
            'bot_response': 'This is testing pyscript with datetime in event data'
        }
    }


def test_lambda_handler_with_date_in_event_data():
    from datetime import date

    source_code = '''
    bot_response = "This is testing pyscript with date in event data"
    '''
    source_code = textwrap.dedent(source_code)
    event = [
        {"name": "SOURCE_CODE", "value": source_code},
        {"name": "PREDEFINED_OBJECTS", "value": {
            'bot': '6744733ec16e7cda801e9783',
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg',
            'date': date(2024, 2, 1)
        }}
    ]
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    assert data['body']["bot_response"] == "This is testing pyscript with date in event data"
    assert data == {
        'statusCode': 200,
        'statusDescription': '200 OK',
        'isBase64Encoded': False,
        'headers': {'Content-Type': 'application/json; charset=utf-8'},
        'body': {
            'bot': '6744733ec16e7cda801e9783',
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg',
            'date': '2024-02-01',
            'bot_response': 'This is testing pyscript with date in event data'
        }
    }


def test_lambda_handler_with_response_in_event_data():
    from requests.models import Response

    response = Response()
    response.status_code = 200
    response._content = b'{"success": true, "message": "Data fetched successfully", "data": {}}'
    response.encoding = 'utf-8'

    source_code = '''
    bot_response = "This is testing pyscript with RESPONSE in event data"
    '''
    source_code = textwrap.dedent(source_code)
    event = [
        {"name": "SOURCE_CODE", "value": source_code},
        {"name": "PREDEFINED_OBJECTS", "value": {
            'bot': '6744733ec16e7cda801e9783',
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg',
            'response': str(response)
        }}
    ]
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    expected_response_str = str(response)
    assert data['body']["bot_response"] == "This is testing pyscript with RESPONSE in event data"
    assert data == {
        'statusCode': 200,
        'statusDescription': '200 OK',
        'isBase64Encoded': False,
        'headers': {'Content-Type': 'application/json; charset=utf-8'},
        'body': {
            'bot': '6744733ec16e7cda801e9783',
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg',
            'response': expected_response_str,
            'bot_response': 'This is testing pyscript with RESPONSE in event data'
        }
    }


@patch("kairon.shared.pyscript.callback_pyscript_utils.SMTP", autospec=True)
def test_lambda_handler_for_send_email(mock_smtp):
    EmailActionConfig(
        action_name="email_action",
        smtp_url="smtp.gmail.com",
        smtp_port=587,
        smtp_password={"value": "test"},
        smtp_userid={"value": "abcsdsldksl"},
        from_email={"value": "testadmin@test.com", "parameter_type": "value"},
        subject="test",
        to_email={"value": ["test@test.com", "test1@test.com"], "parameter_type": "value"},
        response="Email Triggered",
        tls=True,
        bot="test_bot",
        user="test_user"
    ).save()

    source_code = '''
    send_email("email_action",    # email action name should be same as email action
           "hghuge@digite.com",          # from email
           "mahesh.sattala@digite.com",  # to email
           "New Order Placed",    # Subject
           "THIS IS EMAIL BODY"     # body
    )
    bot_response = "Email sent successfully!"
    '''
    source_code = textwrap.dedent(source_code)
    event = {
        'source_code': source_code,
        'predefined_objects': {
            'bot': 'test_bot',
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg'
        }
    }
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    assert data['body']['bot_response'] == 'Email sent successfully!'
    expected = {
        'statusCode': 200,
        'statusDescription': '200 OK',
        'isBase64Encoded': False,
        'headers': {'Content-Type': 'application/json; charset=utf-8'},
        'body': {
            'bot': 'test_bot',
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg',
            'bot_response': 'Email sent successfully!'
        }
    }
    assert data == expected


@patch("kairon.shared.pyscript.callback_pyscript_utils.SMTP", autospec=True)
def test_lambda_handler_for_send_email_without_bot(mock_smtp):
    source_code = '''
    send_email("email_action",    # email action name
           "hghuge@digite.com",   # from email
           "mahesh.sattala@digite.com",  # to email
           "New Order Placed",    # subject
           "THIS IS EMAIL BODY"  # body
    )
    bot_response = "Email sent successfully!"
    '''
    source_code = textwrap.dedent(source_code)

    event = {
        'source_code': source_code,
        'predefined_objects': {
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg'
        }
    }

    data = CallbackUtility.pyscript_handler(event, None)

    assert data['statusCode'] == 422
    assert data['statusDescription'] == '200 OK'
    assert data['isBase64Encoded'] is False
    assert data['headers'] == {
        'Content-Type': 'application/json; charset=utf-8'
    }

    body = data['body']
    assert 'Missing bot id' in body
    assert 'Error on Line 2:' in body
    assert 'Detail: AppException: Missing bot id' in body


@responses.activate
@patch("kairon.shared.pyscript.callback_pyscript_utils.CallbackScriptUtility.add_schedule_job", autospec=True)
@patch("kairon.shared.pyscript.callback_pyscript_utils.uuid7")
@patch("pymongo.collection.Collection.insert_one", autospec=True)
def test_lambda_handler_with_add_schedule_job(
    mock_insert_one,
    mock_uuid7,
    mock_add_job
):
    from uuid6 import uuid7

    with patch.dict(Utility.environment["events"]["executor"], {"type": "aws_lambda"}):
        CallbackConfig(
            name="mng2",
            pyscript_code="state += 1\nbot_response = f'state -> {state}'",
            validation_secret=encrypt_secret("0191703078f779199d90c1a91fe9839f"),
            execution_mode="sync",
            expire_in=0,
            shorten_token=True,
            token_hash="0191703078f87a039906afc0a219dd5c",
            standalone=True,
            standalone_id_path="data.id",
            bot="test_bot",
            token_value="gAAAAABmxKl5tT0UKwkqYi2n9yV1lFAAJKsZEM0G9w7kmN8NIYR9JKF1F9ecZoUY6P9kClUC_QnLXXGLa3T4Xugdry84ioaDtGF9laXcQl_82Fvs9KmKX8xfa4-rJs1cto1Jd6fqeGIT7mR3kn56_EliP83aGoCl_sk9B0-2gPDgt-EJZQ20l-3OaT-rhFoFanjKvRiE8e4xp9sdxxjgDWLbCF3kCtTqTtg6Wovw3mXZoVzxzNEUmd2OGZiO6IsIJJaU202w3CZ2rPnmK8I2aRGg8tMi_-ObOg=="
        ).save()

        fake_uuid = uuid7()
        mock_uuid7.return_value = fake_uuid
        pytest.test_generate_id = fake_uuid.hex
        server_url = Utility.environment["events"]["server_url"]
        http_url = f"{server_url}/api/events/dispatch/{pytest.test_generate_id}"
        responses.add(
            responses.GET,
            http_url,
            json={"data": "state -> 1", "message": "OK", "success": True, "error_code": 0},
            status=200
        )

        source_code = textwrap.dedent("""
            from datetime import datetime

            # fixed trigger time
            trigger_time1 = datetime(2025, 2, 4, 15, 30, 0)

            id = generate_id()
            add_schedule_job('mng2', trigger_time1, {'user': 'test user sep 12'}, 'UTC', id)
            bot_response = "scheduled successfully!"
        """)

        event = {
            'source_code': source_code,
            'predefined_objects': {
                'bot': 'test_bot',
                'sender_id': '917506075263',
                'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                'slot': {},
                'intent': 'k_multimedia_msg'
            }
        }

        data = CallbackUtility.pyscript_handler(event, None)

        assert data['body']['bot_response'] == 'scheduled successfully!'
        assert data == {
            'statusCode': 200,
            'statusDescription': '200 OK',
            'isBase64Encoded': False,
            'headers': {'Content-Type': 'application/json; charset=utf-8'},
            'body': {
                'bot': 'test_bot',
                'sender_id': '917506075263',
                'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                'slot': {},
                'intent': 'k_multimedia_msg',
                'bot_response': 'scheduled successfully!',
                'trigger_time1': '02/04/2025, 15:30:00',
                'id': pytest.test_generate_id
            }
        }


@responses.activate
@patch("kairon.shared.pyscript.callback_pyscript_utils.uuid7")
def test_lambda_handler_with_add_schedule_job_without_bot(mock_uuid7):
    from uuid6 import uuid7

    test_generate_id = uuid7()
    mock_uuid7.return_value = test_generate_id
    server_url = Utility.environment["events"]["server_url"]
    pytest.test_generate_id = test_generate_id.hex
    http_url = f"{server_url}/api/events/dispatch/{pytest.test_generate_id}"
    responses.add(
        method=responses.GET,
        url=http_url,
        json={
            "data": "state -> 1",
            "message": "OK",
            "success": True,
            "error_code": 0
        },
        status=200
    )

    source_code = '''
    from datetime import datetime, timedelta

    trigger_time1 = datetime(2025, 2, 4, 15, 30, 0)
    id = generate_id()

    add_schedule_job(
        'mng2',
        trigger_time1,
        {'user_rajan': 'test rajan sep 12'},
        'UTC',
        id
    )
    bot_response = "scheduled successfully!"
    '''
    source_code = textwrap.dedent(source_code)

    event = {
        'source_code': source_code,
        'predefined_objects': {
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg'
        }
    }

    data = CallbackUtility.pyscript_handler(event, None)

    assert data['statusCode'] == 422
    assert data['statusDescription'] == '200 OK'
    assert data['isBase64Encoded'] is False
    assert data['headers'] == {
        'Content-Type': 'application/json; charset=utf-8'
    }

    body = data['body']
    assert 'Script execution error: Missing bot id' in body



@responses.activate
def test_lambda_handler_with_delete_schedule_job_without_bot():
    server_url = Utility.environment["events"]["server_url"]
    http_url = f"{server_url}/api/events/e8b5a51d4c8a4e6db26e290e5d1d6f94"
    responses.add(
        method=responses.DELETE,
        url=http_url,
        json={
            "data": "Deleted Successfully",
            "message": "OK",
            "success": True,
            "error_code": 0
        },
        status=200
    )

    source_code = '''
    # Delete the scheduled job
    delete_schedule_job('e8b5a51d4c8a4e6db26e290e5d1d6f94')
    bot_response = "deleted successfully!"
    '''
    source_code = textwrap.dedent(source_code)

    event = {
        'source_code': source_code,
        'predefined_objects': {
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg'
        }
    }

    data = CallbackUtility.pyscript_handler(event, None)

    assert data['statusCode'] == 422
    assert data['statusDescription'] == '200 OK'
    assert data['isBase64Encoded'] is False
    assert data['headers'] == {
        'Content-Type': 'application/json; charset=utf-8'
    }

    body = data['body']
    assert 'Script execution error: Missing bot id' in body



@responses.activate
def test_lambda_handler_with_delete_schedule_job_without_event_id():
    server_url = Utility.environment["events"]["server_url"]
    http_url = f"{server_url}/api/events/e8b5a51d4c8a4e6db26e290e5d1d6f94"

    responses.add(
        method=responses.DELETE,
        url=http_url,
        json={
            "data": "Deleted Successfully",
            "message": "OK",
            "success": True,
            "error_code": 0
        },
        status=200
    )

    source_code = '''
    # Delete the scheduled job without an event ID
    delete_schedule_job(False)
    bot_response = "deleted successfully!"
    '''
    source_code = textwrap.dedent(source_code)

    event = {
        'source_code': source_code,
        'predefined_objects': {
            'bot': 'test_bot',
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg'
        }
    }

    data = CallbackUtility.pyscript_handler(event, None)

    assert data['statusCode'] == 422
    assert data['statusDescription'] == '200 OK'
    assert data['isBase64Encoded'] is False
    assert data['headers'] == {
        'Content-Type': 'application/json; charset=utf-8'
    }

    body = data['body']
    assert 'Script execution error: Missing event id' in body



@responses.activate
@patch("kairon.shared.pyscript.shared_pyscript_utils.job_owned_by", return_value=True)
@patch("kairon.shared.pyscript.shared_pyscript_utils.MongoClient")
def test_lambda_handler_with_delete_schedule_job(mock_client, mock_owned):
    server_url = Utility.environment["events"]["server_url"]
    http_url = f"{server_url}/api/events/e8b5a51d4c8a4e6db26e290e5d1d6f94"
    responses.add(
        method=responses.DELETE,
        url=http_url,
        json={"data": "Deleted Successfully", "message": "OK", "success": True, "error_code": 0},
        status=200
    )

    source_code = '''
    # Function to delete the scheduled job (with the adjusted trigger time)
    delete_schedule_job('e8b5a51d4c8a4e6db26e290e5d1d6f94')
    bot_response = "deleted successfully!"
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    assert data['body']['bot_response'] == 'deleted successfully!'
    assert data == {
        'statusCode': 200,
        'statusDescription': '200 OK',
        'isBase64Encoded': False,
        'headers': {'Content-Type': 'application/json; charset=utf-8'},
        'body': {
            'bot': 'test_bot',
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg',
            'bot_response': 'deleted successfully!',
        }
    }


@responses.activate
@patch("kairon.shared.pyscript.shared_pyscript_utils.job_owned_by", return_value=False)
@patch("kairon.shared.pyscript.shared_pyscript_utils.MongoClient")
def test_lambda_handler_delete_schedule_job_not_owner(mock_client, mock_owned):
    event = {'source_code': "delete_schedule_job('e8b5a51d4c8a4e6db26e290e5d1d6f94')",
             'predefined_objects': {'bot': 'test_bot', 'sender_id': '1', 'slot': {}}}
    data = CallbackUtility.pyscript_handler(event, None)
    assert data['statusCode'] == 422
    assert 'Scheduled event not found' in data['body']


def test_pyscript_handler_for_add_data():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api",
            # "is_secure": ["mobile_number"],
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
            }
        }

    sender_id = "919876543210"

    resp = add_data(sender_id,json_data)
    # resp = get_data("testing_crud_api",sender_id,{"name":"Mahesh", "mobile_number":"7760368805"})
    # resp = delete_data("67aafc787f4e6043f050496e",sender_id)
    # resp = update_data("67aafc787f4e6043f050496e",sender_id,json_data)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    bot_response = data['body']['bot_response']
    pytest.collection_id = bot_response['data']['_id']
    assert data == {
        'statusCode': 200,
        'statusDescription': '200 OK',
        'isBase64Encoded': False,
        'headers': {'Content-Type': 'application/json; charset=utf-8'},
        'body': {
            'bot': 'test_bot',
            'sender_id': '919876543210',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg',
            'bot_response': bot_response,
            'json_data': {'collection_name': 'testing_crud_api', 'is_secure': [],
                          'data': {'mobile_number': '919876543210', 'name': 'Mahesh'}},
            'resp': bot_response
        }
    }


def test_pyscript_handler_for_add_data_without_bot():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api",
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
            }
        }

    sender_id = "919876543210"

    resp = add_data(sender_id, json_data)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)

    event = {
        'source_code': source_code,
        'predefined_objects': {
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg'
        }
    }

    data = CallbackUtility.pyscript_handler(event, None)

    assert data['statusCode'] == 422
    assert data['statusDescription'] == '200 OK'
    assert data['isBase64Encoded'] is False
    assert data['headers'] == {
        'Content-Type': 'application/json; charset=utf-8'
    }

    body = data['body']
    assert 'Script execution error: Missing bot id' in body


def test_pyscript_handler_for_get_data():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api",
            # "is_secure": ["mobile_number"],
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
            }
        }

    sender_id = "919876543210"
    resp = add_data(sender_id,json_data)
    resp = get_data("testing_crud_api",sender_id,{"name":"Mahesh", "mobile_number":"919876543210"})
    # resp = delete_data("67aafc787f4e6043f050496e",sender_id)
    # resp = update_data("67aafc787f4e6043f050496e",sender_id,json_data)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    bot_response = data['body']['bot_response']
    print(bot_response)
    assert bot_response['data'][0]['collection_name'] == 'testing_crud_api'
    assert bot_response['data'][0]['is_secure'] == []
    assert bot_response['data'][0]['data'] == {'mobile_number': '919876543210', 'name': 'Mahesh'}
    assert data == {
        'statusCode': 200,
        'statusDescription': '200 OK',
        'isBase64Encoded': False,
        'headers': {'Content-Type': 'application/json; charset=utf-8'},
        'body': {
            'bot': 'test_bot',
            'sender_id': '919876543210',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg',
            'bot_response': bot_response,
            'json_data': {'collection_name': 'testing_crud_api', 'is_secure': [],
                          'data': {'mobile_number': '919876543210', 'name': 'Mahesh'}},
            'resp': bot_response
        }
    }


def test_pyscript_handler_for_get_data_without_bot():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api",
            # "is_secure": ["mobile_number"],
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
            }
        }

    sender_id = "919876543210"

    # resp = add_data(sender_id,json_data)
    resp = get_data("testing_crud_api",sender_id,{"name":"Mahesh", "mobile_number":"919876543210"})
    # resp = delete_data("67aafc787f4e6043f050496e",sender_id)
    # resp = update_data("67aafc787f4e6043f050496e",sender_id,json_data)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    assert data['statusCode'] == 422
    assert data['statusDescription'] == '200 OK'
    assert data['isBase64Encoded'] is False
    assert data['headers'] == {
        'Content-Type': 'application/json; charset=utf-8'
    }
    assert 'Script execution error: Missing bot id' in data['body']


def test_pyscript_handler_for_get_crud_metadata():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api",
            # "is_secure": ["mobile_number"],
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
                "aadhar": "29383989838930",
                "pan": "JJ928392JH",
                "pincode": 538494
            }
        }

    sender_id = "919876543210"

    resp = add_data(sender_id,json_data)
    resp = get_data("testing_crud_api",sender_id,{"name":"Mahesh", "mobile_number":"919876543210"})
    resp = get_crud_metadata("testing_crud_api", sender_id)
    # resp = delete_data("67aafc787f4e6043f050496e",sender_id)
    # resp = update_data("67aafc787f4e6043f050496e",sender_id,json_data)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    bot_response = data['body']['bot_response']
    print(bot_response)
    assert bot_response['properties'] == {
        'mobile_number': {'type': 'string'},
        'name': {'type': 'string'},
        'aadhar': {'type': 'string'},
        'pan': {'type': 'string'},
        'pincode': {'type': 'integer'}
    }
    assert bot_response['required'] == ['aadhar', 'mobile_number', 'name', 'pan', 'pincode']
    assert data == {
        'statusCode': 200,
        'statusDescription': '200 OK',
        'isBase64Encoded': False,
        'headers': {'Content-Type': 'application/json; charset=utf-8'},
        'body': {
            'bot': 'test_bot',
            'sender_id': '919876543210',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg',
            'bot_response': bot_response,
            'json_data': {'collection_name': 'testing_crud_api', 'is_secure': [],
                          'data': {'mobile_number': '919876543210', 'name': 'Mahesh', 'aadhar': '29383989838930',
                                   'pan': 'JJ928392JH', 'pincode': 538494}},
            'resp': bot_response
        }
    }


def test_pyscript_handler_for_get_crud_metadata_without_bot():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api",
            # "is_secure": ["mobile_number"],
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
                "aadhar": "29383989838930",
                "pan": "JJ928392JH",
                "pincode": 538494
            }
        }

    sender_id = "919876543210"

    resp = add_data(sender_id,json_data)
    resp = get_data("testing_crud_api",sender_id,{"name":"Mahesh", "mobile_number":"919876543210"})
    resp = get_crud_metadata("testing_crud_api", sender_id)
    # resp = delete_data("67aafc787f4e6043f050496e",sender_id)
    # resp = update_data("67aafc787f4e6043f050496e",sender_id,json_data)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    assert data['statusCode'] == 422
    assert data['statusDescription'] == '200 OK'
    assert data['isBase64Encoded'] is False
    assert data['headers'] == {
        'Content-Type': 'application/json; charset=utf-8'
    }
    assert 'Script execution error: Missing bot id' in data['body']


def test_pyscript_handler_for_get_crud_metadata_without_collection_name():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api",
            # "is_secure": ["mobile_number"],
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
                "aadhar": "29383989838930",
                "pan": "JJ928392JH",
                "pincode": 538494
            }
        }

    sender_id = "919876543210"

    resp = add_data(sender_id,json_data)
    resp = get_data("testing_crud_api",sender_id,{"name":"Mahesh", "mobile_number":"919876543210"})
    resp = get_crud_metadata("", sender_id)
    # resp = delete_data("67aafc787f4e6043f050496e",sender_id)
    # resp = update_data("67aafc787f4e6043f050496e",sender_id,json_data)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    assert data['statusCode'] == 422
    assert data['statusDescription'] == '200 OK'
    assert data['isBase64Encoded'] is False
    assert data['headers'] == {
        'Content-Type': 'application/json; charset=utf-8'
    }
    assert 'Script execution error: Missing collection name' in data['body']


def test_pyscript_handler_for_update_data():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api",
            # "is_secure": ["mobile_number"],
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
            }
        }
    update_json_data = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "data": {
            "mobile_number": "919876543210",
            "name": "Mahesh SV",
        }
    }
    sender_id = "919876543210"

    resp = add_data(sender_id,json_data)
    collection_id=str(resp['data']['_id'])
    resp = update_data(collection_id, sender_id, update_json_data)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    bot_response = data['body']['bot_response']
    print(data)
    bot_response_id = (
        data['body']['bot_response']['data']['_id']
        if data.get('body', {}).get('bot_response', {}).get('data')
        else None
    )
    assert bot_response == {'message': 'Record updated!', 'data': {'_id': bot_response_id}}


def test_pyscript_handler_for_update_data_without_bot():
    json_data = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "data": {
            "mobile_number": "919876543210",
            "name": "Mahesh SV",
        }
    }
    sender_id = "919876543210"
    source_code = f'''
        json_data = {json_data}
        sender_id = {sender_id!r}
        collection_id = {pytest.collection_id!r}  

        # Uncomment based on the operation you want to perform
        # resp = add_data(sender_id, json_data)
        # resp = get_data("testing_crud_api", sender_id, {{"name": "Mahesh", "mobile_number": "7760368805"}})
        # resp = delete_data(collection_id, sender_id)
        resp = update_data(collection_id, sender_id, json_data)

        bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    assert data['statusCode'] == 422
    assert data['statusDescription'] == '200 OK'
    assert data['isBase64Encoded'] is False
    assert data['headers'] == {
        'Content-Type': 'application/json; charset=utf-8'
    }
    assert 'Script execution error: Missing bot id' in data['body']


def test_pyscript_handler_for_get_data_after_update():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api",
            # "is_secure": ["mobile_number"],
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
            }
        }
    update_json_data = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "data": {
            "mobile_number": "919876543210",
            "name": "Mahesh SV",
        }
    }
    sender_id = "919876543210"

    resp = add_data(sender_id,json_data)
    collection_id=str(resp['data']['_id'])
    update_resp = update_data(collection_id,sender_id,update_json_data)
    resp = get_data("testing_crud_api",sender_id,{"name":"Mahesh SV", "mobile_number":"919876543210"})

    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    bot_response = data['body']['bot_response']
    print(bot_response)
    assert bot_response['data'][0]['collection_name'] == 'testing_crud_api'
    assert bot_response['data'][0]['is_secure'] == []
    assert bot_response['data'][0]['data'] == {'mobile_number': '919876543210', 'name': 'Mahesh SV'}


def test_pyscript_handler_for_delete_data():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api1",
            # "is_secure": ["mobile_number"],
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
            }
        }

    sender_id = "919876543210"

    resp = add_data(sender_id,json_data)
    collection_id=str(resp['data']['_id'])
    resp = delete_data(collection_id,sender_id) 
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    bot_response = data['body']['bot_response']
    collection_id = bot_response['data']['_id']
    print(bot_response)
    assert bot_response == {'message': f'Collection with ID {collection_id} has been successfully deleted.',
                            'data': {'_id': collection_id}}


def test_pyscript_handler_for_delete_data_without_bot():
    json_data = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "data": {
            "mobile_number": "919876543210",
            "name": "Mahesh SV",
        }
    }
    sender_id = "919876543210"
    source_code = f'''
        json_data = {json_data}
        sender_id = {sender_id!r}
        collection_id = {pytest.collection_id!r}  

        # Uncomment based on the operation you want to perform
        # resp = add_data(sender_id, json_data)
        # resp = get_data("testing_crud_api", sender_id, {{"name": "Mahesh", "mobile_number": "7760368805"}})
        resp = delete_data(collection_id, sender_id)
        # resp = update_data(collection_id, sender_id, json_data)

        bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    assert data['statusCode'] == 422
    assert data['statusDescription'] == '200 OK'
    assert data['isBase64Encoded'] is False
    assert data['headers'] == {
        'Content-Type': 'application/json; charset=utf-8'
    }
    assert 'Script execution error: Missing bot id' in data['body']


def test_pyscript_handler_for_get_data_after_delete():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api",
            # "is_secure": ["mobile_number"],
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
            }
        }

    sender_id = "919876543210"

    # resp = add_data(sender_id,json_data)
    resp = get_data("testing_crud_api",sender_id,{"name":"Mahesh SV", "mobile_number":"919876543210"})
    # resp = delete_data("67aafc787f4e6043f050496e",sender_id)
    # resp = update_data("67aafc787f4e6043f050496e",sender_id,json_data)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    print(data)
    bot_response = data['body']['bot_response']
    print(bot_response)
    assert bot_response == {'data': []}
    assert data == {
        'statusCode': 200,
        'statusDescription': '200 OK',
        'isBase64Encoded': False,
        'headers': {'Content-Type': 'application/json; charset=utf-8'},
        'body': {
            'bot': 'test_bot',
            'sender_id': '919876543210',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg',
            'bot_response': bot_response,
            'json_data': {'collection_name': 'testing_crud_api', 'is_secure': [],
                          'data': {'mobile_number': '919876543210', 'name': 'Mahesh'}},
            'resp': bot_response
        }
    }


def test_generate_id():
    uuid1 = CallbackScriptUtility.generate_id()
    uuid2 = CallbackScriptUtility.generate_id()

    assert isinstance(uuid1, str)
    assert isinstance(uuid2, str)
    assert len(uuid1) == 32
    assert len(uuid2) == 32
    assert uuid1 != uuid2


def test_datetime_to_utc_timestamp():
    dt = datetime(2024, 3, 27, 12, 30, 45, 123456, tzinfo=timezone.utc)
    expected_timestamp = timegm(dt.utctimetuple()) + dt.microsecond / 1000000

    assert CallbackScriptUtility.datetime_to_utc_timestamp(dt) == expected_timestamp


def test_datetime_to_utc_timestamp_none():
    assert CallbackScriptUtility.datetime_to_utc_timestamp(None) is None


def test_get_data_missing_bot():
    with pytest.raises(Exception, match="Missing bot id"):
        PyscriptSharedUtility.get_data("TestCollection", "user1", {"field": "value"}, bot=None)


@patch.object(PyscriptSharedUtility, "fetch_collection_data", return_value=[{"dummy": "data"}])
def test_get_data_success(mock_fetch):
    collection_name = "TestCollection"
    user = "user1"
    data_filter = {"field": "value"}
    bot = "TestBot"

    result = PyscriptSharedUtility.get_data(collection_name, user, data_filter, bot=bot)

    expected_query = {
        "bot": bot,
        "collection_name": collection_name.lower(),
        "filterable_attrs": {"$elemMatch": {"k": "field", "v": "value"}},
    }

    mock_fetch.assert_called_once_with(expected_query)

    assert result == {"data": [{"dummy": "data"}]}

@patch.object(PyscriptSharedUtility, "fetch_collection_data", return_value=[{"dummy": "data"}])
def test_get_data_with_datetime_kwargs(mock_fetch):
    collection_name = "TestCollection"
    user = "user1"
    data_filter = {"field": "value"}
    bot = "TestBot"

    # Different datetime formats
    iso_start_time = "2025-04-10T10:13:45.871+00:00"
    date_start_time = date(2025, 4, 10)
    naive_dt = datetime(2025, 4, 10, 10, 13)
    aware_dt = datetime(2025, 4, 10, 10, 13, tzinfo=pytz.UTC)

    for start_time in [iso_start_time, date_start_time, naive_dt, aware_dt]:
        kwargs = {"start_time": start_time}
        result = PyscriptSharedUtility.get_data(collection_name, user, data_filter, kwargs=kwargs.copy(), bot=bot)

        # Ensure datetime for assertion
        expected_time = PyscriptSharedUtility.ensure_datetime(start_time)
        expected_query = {
            "bot": bot,
            "collection_name": collection_name.lower(),
            "timestamp": {"$gte": expected_time},
            "filterable_attrs": {"$elemMatch": {"k": "field", "v": "value"}},
        }

        mock_fetch.assert_called_with(expected_query)
        assert result == {"data": [{"dummy": "data"}]}

def test_ensure_datetime_from_str():
    dt_str = "2025-04-10T10:13:45.871+00:00"
    result = PyscriptSharedUtility.ensure_datetime(dt_str)
    assert result == isoparse(dt_str)
    assert result.tzinfo is not None

def test_ensure_datetime_from_date():
    dt_date = date(2025, 4, 10)
    result = PyscriptSharedUtility.ensure_datetime(dt_date)
    expected = datetime(2025, 4, 10, 0, 0, 0, tzinfo=pytz.UTC)
    assert result == expected

def test_ensure_datetime_from_naive_datetime():
    naive_dt = datetime(2025, 4, 10, 10, 0, 0)
    result = PyscriptSharedUtility.ensure_datetime(naive_dt)
    assert result == naive_dt.replace(tzinfo=pytz.UTC)

def test_ensure_datetime_from_aware_datetime():
    aware_dt = datetime(2025, 4, 10, 10, 0, 0, tzinfo=pytz.UTC)
    result = PyscriptSharedUtility.ensure_datetime(aware_dt)
    assert result == aware_dt

def test_fetch_collection_data_success():
    """Test fetch_collection_data with valid query returning data."""

    mock_data = {
        "_id": "12345",
        "collection_name": "test_collection",
        "timestamp": "2024-08-07T07:03:06.905+00:00",
        "is_secure": True,
        "is_non_editable": False,
        "data": "encrypted_data"
    }

    mock_object = MagicMock()
    mock_object.to_mongo.return_value.to_dict.return_value = mock_data

    with patch("kairon.shared.cognition.data_objects.CollectionData.objects", return_value=[mock_object]), \
            patch("kairon.shared.data.collection_processor.DataProcessor.prepare_decrypted_data",
                  return_value="decrypted_data"):
        results = list(PyscriptSharedUtility.fetch_collection_data({"some_field": "some_value"}))

    assert len(results) == 1
    assert results[0] == {
        "_id": "12345",
        "collection_name": "test_collection",
        "timestamp": "2024-08-07T07:03:06.905+00:00",
        "is_secure": True,
        "is_non_editable": False,
        "data": "decrypted_data"
    }


def test_fetch_collection_data_empty_result():
    """Test fetch_collection_data when no matching documents exist."""

    with patch("kairon.shared.cognition.data_objects.CollectionData.objects", return_value=[]):
        results = list(PyscriptSharedUtility.fetch_collection_data({"some_field": "no_match"}))

    assert results == []


def test_get_crud_metadata_without_bot():
    data1 = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "is_non_editable": [],
        "timestamp": "2024-08-07T07:03:06.905+00:00",
        "data": {
            "mobile_number": "919876543210",
            "name": "Mahesh",
            "aadhar": "29383989838930",
            "pan": "JJ928392JH",
            "pincode": 538494
        }
    }
    data2 = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "is_non_editable": [],
        "timestamp": "2024-08-07T07:03:06.905+00:00",
        "data": {
            "mobile_number": 919876543210,
            "name": "Mahesh",
            "aadhar": 29383989838930,
            "pan": "JJ928392JH",
            "pincode": 538494
        }
    }
    mock_doc1 = MagicMock()
    mock_doc1.data = data1

    mock_doc2 = MagicMock()
    mock_doc2.data = data2

    mock_queryset = [mock_doc1, mock_doc2]

    with pytest.raises(Exception, match="Missing bot id"):
        PyscriptSharedUtility.get_crud_metadata('testing_crud_api', 'test_user')


def test_get_crud_metadata_without_collection_name():
    data1 = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "is_non_editable": [],
        "timestamp": "2024-08-07T07:03:06.905+00:00",
        "data": {
            "mobile_number": "919876543210",
            "name": "Mahesh",
            "aadhar": "29383989838930",
            "pan": "JJ928392JH",
            "pincode": 538494
        }
    }
    data2 = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "is_non_editable": [],
        "timestamp": "2024-08-07T07:03:06.905+00:00",
        "data": {
            "mobile_number": 919876543210,
            "name": "Mahesh",
            "aadhar": 29383989838930,
            "pan": "JJ928392JH",
            "pincode": 538494
        }
    }
    mock_doc1 = MagicMock()
    mock_doc1.data = data1

    mock_doc2 = MagicMock()
    mock_doc2.data = data2

    mock_queryset = [mock_doc1, mock_doc2]
    with pytest.raises(Exception, match="Missing collection name"):
        PyscriptSharedUtility.get_crud_metadata(collection_name="", bot='test_bot', user='test_user')


def test_get_crud_metadata_with_unsupported_data():
    from bson.int64 import Int64
    from bson.decimal128 import Decimal128
    from bson.objectid import ObjectId
    from datetime import datetime
    import uuid

    data1 = {
        "phone_number": Int64(919876543210),
        "credit_limit": Decimal128("12345.67"),
        "customer_id": ObjectId("64cfe7d2f1a4b59c4e6c6d11"),
        "joined_at": datetime.utcnow(),
        "session_uuid": uuid.UUID("550e8400-e29b-41d4-a716-446655440000"),
        "profile_image": b"hello world"
    }

    data2 = {
        "phone_number": Int64(919876543201),
        "credit_limit": Decimal128("12111.67"),
        "customer_id": ObjectId("64cfe7d2f1a4b59c4e6c6d11"),
        "joined_at": datetime.utcnow(),
        "session_uuid": uuid.UUID("550e8400-e29b-41d4-a716-446655440000"),
        "profile_image": b"hello world buddy"
    }
    mock_doc1 = MagicMock()
    mock_doc1.data = data1

    mock_doc2 = MagicMock()
    mock_doc2.data = data2

    mock_queryset = MagicMock()
    mock_queryset.limit.return_value = [mock_doc1, mock_doc2]

    with patch("kairon.shared.cognition.data_objects.CollectionData.objects", return_value=mock_queryset):
        result = PyscriptSharedUtility.get_crud_metadata('testing_crud_api', 'test_user', 'test_bot')
        assert result == {
            '$schema': 'http://json-schema.org/schema#',
            'type': 'object',
            'properties': {
                'phone_number': {'type': 'integer'},
                'credit_limit': {'type': 'number'},
                'customer_id': {'type': 'string'},
                'joined_at': {'type': 'string'},
                'session_uuid': {'type': 'string'},
                'profile_image': {'type': 'string'}
            },
            'required': ['credit_limit', 'customer_id', 'joined_at', 'phone_number', 'profile_image', 'session_uuid']
        }



def test_get_crud_metadata():
    data1 = {
        "mobile_number": "919876543210",
        "name": "Mahesh",
        "aadhar": "29383989838930",
        "pan": "JJ928392JH",
        "pincode": 538494
    }

    data2 = {
        "mobile_number": 919876543210,
        "name": "Mahesh",
        "aadhar": 29383989838930,
        "pan": "JJ928392JH",
        "pincode": 538494
    }
    mock_doc1 = MagicMock()
    mock_doc1.data = data1

    mock_doc2 = MagicMock()
    mock_doc2.data = data2

    mock_queryset = MagicMock()
    mock_queryset.limit.return_value = [mock_doc1, mock_doc2]

    with patch("kairon.shared.cognition.data_objects.CollectionData.objects", return_value=mock_queryset):
        result = PyscriptSharedUtility.get_crud_metadata('testing_crud_api', 'test_user', 'test_bot')
        assert result == {
            '$schema': 'http://json-schema.org/schema#',
            'type': 'object',
            'properties': {
                'mobile_number': {'type': ['integer', 'string']},
                'name': {'type': 'string'},
                'aadhar': {'type': ['integer', 'string']},
                'pan': {'type': 'string'},
                'pincode': {'type': 'integer'}
            },
            'required': ['aadhar', 'mobile_number', 'name', 'pan', 'pincode']
        }


def test_get_crud_metadata_with_object_error():
    import numpy as np

    data1 = {
        "mobile_number": "919876543210",
        "name": "Mahesh",
        "aadhar": "29383989838930",
        "pan": "JJ928392JH",
        "pincode": 538494
    }

    data2 = {
        "mobile_number": 919876543210,
        "name": "Mahesh",
        "aadhar": 29383989838930,
        "pan": "JJ928392JH",
        "pincode": 538494
    }
    data2["mobile_number"] = np.int64(data2["mobile_number"])
    data2["aadhar"] = np.int64(data2["aadhar"])
    mock_doc1 = MagicMock()
    mock_doc1.data = data1

    mock_doc2 = MagicMock()
    mock_doc2.data = data2

    mock_queryset = MagicMock()
    mock_queryset.limit.return_value = [mock_doc1, mock_doc2]

    with patch("kairon.shared.cognition.data_objects.CollectionData.objects", return_value=mock_queryset):
        result = PyscriptSharedUtility.get_crud_metadata('testing_crud_api', 'test_user', 'test_bot')
        assert result == {
            '$schema': 'http://json-schema.org/schema#',
            'type': 'object',
            'properties': {
                'mobile_number': {'type': 'string'},
                'name': {'type': 'string'},
                'aadhar': {'type': 'string'},
                'pan': {'type': 'string'},
                'pincode': {'type': 'integer'}
            },
            'required': ['aadhar', 'mobile_number', 'name', 'pan', 'pincode']
        }


def test_get_crud_metadata_with_no_data():
    data1 = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "is_non_editable": [],
        "timestamp": "2024-08-07T07:03:06.905+00:00",
    }
    data2 = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "is_non_editable": [],
        "timestamp": "2024-08-07T07:03:06.905+00:00",
    }
    mock_doc1 = MagicMock()
    mock_doc1.data = None

    mock_doc2 = MagicMock()
    mock_doc2.data = None

    mock_queryset = MagicMock()
    mock_queryset.limit.return_value = [mock_doc1, mock_doc2]

    with patch("kairon.shared.cognition.data_objects.CollectionData.objects", return_value=mock_queryset):
        result = PyscriptSharedUtility.get_crud_metadata('testing_crud_api', 'test_user', 'test_bot')
        assert result == {'$schema': 'http://json-schema.org/schema#', 'type': 'object'}


def test_get_crud_metadata_with_invalid_data():
    data1 = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "is_non_editable": [],
        "timestamp": "2024-08-07T07:03:06.905+00:00",
        "data": []
    }
    data2 = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "is_non_editable": [],
        "timestamp": "2024-08-07T07:03:06.905+00:00",
        "data": []
    }
    mock_doc1 = MagicMock()
    mock_doc1.data = []

    mock_doc2 = MagicMock()
    mock_doc2.data = []

    mock_queryset = MagicMock()
    mock_queryset.limit.return_value = [mock_doc1, mock_doc2]

    with patch("kairon.shared.cognition.data_objects.CollectionData.objects", return_value=mock_queryset):
        result = PyscriptSharedUtility.get_crud_metadata('testing_crud_api', 'test_user', 'test_bot')
        assert result == {'$schema': 'http://json-schema.org/schema#', 'type': 'object'}


def test_get_crud_metadata_without_data():
    data1 = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "is_non_editable": [],
        "timestamp": "2024-08-07T07:03:06.905+00:00",
        "data": {}
    }
    data2 = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "is_non_editable": [],
        "timestamp": "2024-08-07T07:03:06.905+00:00",
        "data": {}
    }
    mock_doc1 = MagicMock()
    mock_doc1.data = {}

    mock_doc2 = MagicMock()
    mock_doc2.data = {}

    mock_queryset = MagicMock()
    mock_queryset.limit.return_value = [mock_doc1, mock_doc2]

    with patch("kairon.shared.cognition.data_objects.CollectionData.objects", return_value=mock_queryset):
        result = PyscriptSharedUtility.get_crud_metadata('testing_crud_api', 'test_user', 'test_bot')
        assert result == {'$schema': 'http://json-schema.org/schema#', 'type': 'object'}


def test_fetch_collection_data_without_collection_name():
    """Test fetch_collection_data when collection_name is missing in the document."""

    mock_data = {
        "_id": "67890",
        "is_secure": False,
        "is_non_editable": True,
        "timestamp": "2024-08-07T07:03:06.905+00:00",
        "data": "encrypted_data"
    }

    mock_object = MagicMock()
    mock_object.to_mongo.return_value.to_dict.return_value = mock_data

    with patch("kairon.shared.cognition.data_objects.CollectionData.objects", return_value=[mock_object]), \
            patch("kairon.shared.data.collection_processor.DataProcessor.prepare_decrypted_data",
                  return_value="decrypted_data"):
        results = list(PyscriptSharedUtility.fetch_collection_data({"some_field": "some_value"}))

    assert len(results) == 1
    assert results[0] == {
        "_id": "67890",
        "collection_name": None,  # collection_name is missing
        "is_secure": False,
        "is_non_editable": True,
        "timestamp": "2024-08-07T07:03:06.905+00:00",
        "data": "decrypted_data"
    }


def test_fetch_collection_data_handles_exceptions():
    """Test fetch_collection_data when an exception occurs during iteration."""

    mock_object = MagicMock()
    mock_object.to_mongo.side_effect = Exception("Database error")

    with patch("kairon.shared.cognition.data_objects.CollectionData.objects", return_value=[mock_object]):
        with pytest.raises(Exception, match="Database error"):
            list(PyscriptSharedUtility.fetch_collection_data({"some_field": "some_value"}))


def test_add_data_missing_bot():
    with pytest.raises(Exception, match="Missing bot id"):
        PyscriptSharedUtility.add_data("test_user", {"key": "value"}, bot=None)


@patch('kairon.shared.data.collection_processor.DataProcessor.save_collection_data')
def test_add_data_success(mock_save):
    mock_save.return_value = "collection_id_123"
    result = PyscriptSharedUtility.add_data("test_user", {"key": "value"}, bot="test_bot")

    mock_save.assert_called_once_with({"key": "value"}, "test_user", "test_bot")

    expected = {
        "message": "Record saved!",
        "data": {"_id": "collection_id_123"}
    }
    assert result == expected


def test_update_data_missing_bot():
    with pytest.raises(Exception, match="Missing bot id"):
        PyscriptSharedUtility.update_data("id_123", "test_user", {"key": "value"}, bot=None)


@patch('kairon.shared.data.collection_processor.DataProcessor.update_collection_data')
def test_update_data_success(mock_update):
    mock_update.return_value = "updated_id_123"
    result = PyscriptSharedUtility.update_data("id_123", "test_user", {"key": "value"}, bot="test_bot")

    mock_update.assert_called_once_with("id_123", {"key": "value"}, "test_user", "test_bot")

    expected = {
        "message": "Record updated!",
        "data": {"_id": "updated_id_123"}
    }
    assert result == expected


def test_delete_data_missing_bot():
    with pytest.raises(Exception, match="Missing bot id"):
        PyscriptSharedUtility.delete_data("id_123", "test_user", bot=None)


@patch('kairon.shared.data.collection_processor.DataProcessor.delete_collection_data')
def test_delete_data_success(mock_delete):
    result = PyscriptSharedUtility.delete_data("id_123", "test_user", bot="test_bot")

    mock_delete.assert_called_once_with("id_123", "test_bot", "test_user")

    expected = {
        "message": "Collection with ID id_123 has been successfully deleted.",
        "data": {"_id": "id_123"}
    }
    assert result == expected


def test_perform_cleanup():
    local_vars = {
        "a": lambda x: x,
        "b": __import__("math"),
        "c": datetime(2025, 3, 28, 14, 30, 0),
        "d": date(2025, 3, 28),
        "f": "normal string",
        "g": 123,
    }

    # Call the function under test.
    result = CallbackUtility.perform_cleanup(local_vars)

    # Expected result after filtering and formatting.
    expected = {
        "c": "03/28/2025, 14:30:00",
        "d": "2025-03-28",
        "f": "normal string",
        "g": 123,
    }

    assert result == expected


def test_send_email_direct():
    mock_email_config = MagicMock()
    mock_email_config.to_mongo.return_value.to_dict.return_value = {
        "smtp_url": "smtp.gmail.com",
        "smtp_port": 587,
        "tls": True,
        "smtp_userid": {"value": "user@example.com"},
        "smtp_password": {"value": "password123"}
    }
    with patch.object(EmailActionConfig, "objects",
                      return_value=MagicMock(first=MagicMock(return_value=mock_email_config))) as mock_objects, \
            patch.object(CallbackScriptUtility, "trigger_email") as mock_trigger_email:
        CallbackScriptUtility.send_email(
            email_action="send_mail",
            from_email="from@example.com",
            to_email="to@example.com",
            subject="Test Subject",
            body="Test Body",
            bot="bot123"
        )
        mock_objects.assert_called_once_with(bot="bot123", action_name="send_mail")
        mock_trigger_email.assert_called_once_with(
            email=["to@example.com"],
            subject="Test Subject",
            body="Test Body",
            smtp_url="smtp.gmail.com",
            smtp_port=587,
            sender_email="from@example.com",
            smtp_password="password123",
            smtp_userid="user@example.com",
            tls=True
        )


def test_send_email_missing_bot_direct():
    with pytest.raises(Exception, match="Missing bot id"):
        CallbackScriptUtility.send_email(
            email_action="send_mail",
            from_email="from@example.com",
            to_email="to@example.com",
            subject="Test Subject",
            body="Test Body",
            bot=""
        )


def dummy_uuid7():
    return type("DummyUUID", (), {"hex": "fixed_uuid"})


def dummy_execute_task(*args, **kwargs):
    return "executed"


class DummyDateTrigger:
    def __init__(self, run_date, timezone):
        self.run_date = run_date
        self.timezone = timezone

    def get_next_fire_time(self, prev_fire_time, now):
        return datetime(2025, 1, 2, tzinfo=timezone.utc)


class DummyCollection:
    def __init__(self):
        self.inserted = None

    def insert_one(self, doc):
        self.inserted = doc

    def update_one(self, *args, **kwargs):
        return None

    pending = 0

    def find(self, *args, **kwargs):
        return []

    def count_documents(self, *args, **kwargs):
        return self.pending


class DummyDB:
    def __init__(self, collection):
        self._collection = collection

    def get_collection(self, name):
        return self._collection


class DummyMongoClient:
    def __init__(self, url):
        self.url = url

    def get_database(self, name):
        return DummyDB(DummyCollection())


def test_add_schedule_job_rejects_path_in_event_id():
    called = {}

    def boom(bot, name):
        called["hit"] = True
        return {"pyscript_code": "dummy_code"}

    with patch.object(CallbackConfig, "get_entry", boom):
        with pytest.raises(AppException, match="Event id is not allowed"):
            CallbackScriptUtility.add_schedule_job(
                schedule_action="test_action",
                date_time=datetime.now(timezone.utc),
                data={},
                timezone="UTC",
                _id="../../../api/mail/stop/victim",
                bot="attacker",
            )
    assert called == {}


def test_add_schedule_job_missing_bot():
    with pytest.raises(Exception, match="Missing bot id"):
        CallbackScriptUtility.add_schedule_job(
            schedule_action="test_action",
            date_time=datetime.now(timezone.utc),
            data={},
            timezone="UTC",
            _id="any_id",
            bot=None,
        )


def test_add_schedule_job_http_failure(monkeypatch):
    schedule_action = "test_action"
    date_time = datetime(2025, 1, 1, tzinfo=timezone.utc)
    data = {"initial": "value"}
    tz = "UTC"
    _id = "provided_id"
    bot = "test_bot"
    kwargs_in = None

    monkeypatch.setattr("kairon.shared.pyscript.callback_pyscript_utils.uuid7", dummy_uuid7)

    monkeypatch.setattr(CallbackConfig, "get_entry", lambda bot, name: {"pyscript_code": "dummy_code"})

    dummy_executor = type("DummyExecutor", (), {"execute_task": dummy_execute_task})()
    monkeypatch.setattr(ExecutorFactory, "get_executor_for_data", lambda data: dummy_executor)

    monkeypatch.setattr(obj_to_ref, "__call__", lambda self, func: func)

    monkeyatch_target = "apscheduler.util.obj_to_ref"
    monkeypatch.setattr(monkeyatch_target, lambda x: x)

    monkeypatch.setattr(DateTrigger, "__init__", lambda self, run_date, **kwargs: setattr(self, "run_date", run_date))
    monkeypatch.setattr(DateTrigger, "get_next_fire_time", lambda self, a, b: datetime(2025, 1, 2, tzinfo=timezone.utc))

    monkeypatch.setattr(Utility, "environment", {
        'database': {'url': 'mongodb://dummy'},
        'events': {
            'queue': {'name': 'dummy_db'},
            'scheduler': {'collection': 'dummy_collection'},
            'server_url': 'http://dummy_server'
        }
    })

    monkeypatch.setattr(MongoClient, "__init__", lambda self, url: None)
    monkeypatch.setattr(MongoClient, "get_database", lambda self, name: DummyDB(DummyCollection()))

    monkeypatch.setattr(ActionUtility, "execute_http_request",
                        lambda url, method, **kwargs: {"success": False, "error": "error message"})

    monkeypatch.setattr(CallbackScriptUtility, "datetime_to_utc_timestamp", lambda dt: 1234567890)

    with pytest.raises(Exception) as exc_info:
        CallbackScriptUtility.add_schedule_job(schedule_action, date_time, data, tz, _id=_id, bot=bot, kwargs=kwargs_in)
    assert "error message" in str(exc_info.value)

import kairon.shared.pyscript.callback_pyscript_utils as mod

def dummy_uuid7():
    class FakeUUID:
        hex = "fixed_uuid"
    return FakeUUID()
def test_add_schedule_job_success(monkeypatch):
    schedule_action = "test_action"
    date_time = datetime(2025, 1, 1, tzinfo=timezone.utc)

    data = None
    tz = "UTC"
    _id = None
    bot = "test_bot"
    kwargs_in = None
    monkeypatch.setattr(mod, "uuid7", dummy_uuid7)

    monkeypatch.setattr(CallbackConfig, "get_entry", lambda bot, name: {"pyscript_code": "dummy_code"})

    dummy_executor = type("DummyExecutor", (), {"execute_task": dummy_execute_task})()
    monkeypatch.setattr(ExecutorFactory, "get_executor_for_data", lambda data: dummy_executor)

    monkeypatch.setattr(obj_to_ref, "__call__", lambda self, func: func)

    monkeyatch_target = "apscheduler.util.obj_to_ref"
    monkeypatch.setattr(monkeyatch_target, lambda x: x)

    monkeypatch.setattr(DateTrigger, "__init__", lambda self, run_date, **kwargs: setattr(self, "run_date", run_date))
    fixed_next_run_time = datetime(2025, 1, 2, tzinfo=timezone.utc)
    monkeypatch.setattr(DateTrigger, "get_next_fire_time", lambda self, a, b: fixed_next_run_time)

    monkeypatch.setattr(Utility, "environment", {
        'database': {'url': 'mongodb://dummy'},
        'events': {
            'queue': {'name': 'dummy_db'},
            'scheduler': {'collection': 'dummy_collection'},
            'server_url': 'http://dummy_server'
        }
    })

    dummy_collection = DummyCollection()
    dummy_db = DummyDB(dummy_collection)

    monkeypatch.setattr(MongoClient, "__init__", lambda self, url: None)
    monkeypatch.setattr(MongoClient, "get_database", lambda self, name: dummy_db)

    monkeypatch.setattr(ActionUtility, "execute_http_request", lambda url, method, **kwargs: {"success": True})

    monkeypatch.setattr(CallbackScriptUtility, "datetime_to_utc_timestamp", lambda dt: 1234567890)

    result = CallbackScriptUtility.add_schedule_job(schedule_action, date_time, data, tz, _id=_id, bot=bot, kwargs=kwargs_in)

    inserted_doc = dummy_collection.inserted
    assert inserted_doc is not None
    assert inserted_doc['_id'] == "fixed_uuid"
    assert inserted_doc['next_run_time'] == 1234567890


def test_delete_schedule_job_success(monkeypatch):
    event_id = "test_event"
    bot = "test_bot"

    mock_execute_http_request = MagicMock(return_value={"success": True})
    monkeypatch.setattr(ActionUtility, "execute_http_request", mock_execute_http_request)
    monkeypatch.setattr(MongoClient, "__init__", lambda self, url: None)
    monkeypatch.setattr(MongoClient, "get_database", lambda self, name: object())
    monkeypatch.setattr(
        "kairon.shared.pyscript.shared_pyscript_utils.job_owned_by",
        lambda database, event_id, bot: True,
    )

    mock_env = {
        "events": {"server_url": "http://mockserver.com", "queue": {"name": "db"}},
        "database": {"url": "mongodb://dummy"},
    }
    monkeypatch.setattr(Utility, "environment", mock_env)

    PyscriptSharedUtility.delete_schedule_job(event_id, bot)

    mock_execute_http_request.assert_called_once_with(
        "http://mockserver.com/api/events/test_event", "DELETE", headers={}
    )


def test_delete_schedule_job_missing_bot():
    event_id = "test_event"
    bot = ""

    with pytest.raises(Exception, match="Missing bot id"):
        PyscriptSharedUtility.delete_schedule_job(event_id, bot)


def test_delete_schedule_job_missing_event():
    event_id = ""
    bot = "test_bot"

    with pytest.raises(Exception, match="Missing event id"):
        PyscriptSharedUtility.delete_schedule_job(event_id, bot)


def test_delete_schedule_job_failure(monkeypatch):
    event_id = "test_event"
    bot = "test_bot"

    mock_execute_http_request = MagicMock(return_value={"success": False, "error": "Failed to delete"})
    monkeypatch.setattr(ActionUtility, "execute_http_request", mock_execute_http_request)
    monkeypatch.setattr(MongoClient, "__init__", lambda self, url: None)
    monkeypatch.setattr(MongoClient, "get_database", lambda self, name: object())
    monkeypatch.setattr(
        "kairon.shared.pyscript.shared_pyscript_utils.job_owned_by",
        lambda database, event_id, bot: True,
    )

    mock_env = {
        "events": {"server_url": "http://mockserver.com", "queue": {"name": "db"}},
        "database": {"url": "mongodb://dummy"},
    }
    monkeypatch.setattr(Utility, "environment", mock_env)

    with pytest.raises(Exception, match="{'success': False, 'error': 'Failed to delete'}"):
        PyscriptSharedUtility.delete_schedule_job(event_id, bot)

    mock_execute_http_request.assert_called_once_with(
        "http://mockserver.com/api/events/test_event", "DELETE", headers={}
    )

@pytest.mark.asyncio
@responses.activate
@patch("kairon.shared.chat.user_media.UserMedia.get_media_content_buffer")
def test_pyscript_handler_for_upload_media_success(mock_get_buffer):
    expected_external_media_id = "abc123"
    bot = "test_bot"

    UserMediaData(
        media_id="0196c9efbf547b81a66ba2af7b72d5aa",
        filename="Upload_Download Data.pdf",
        extension=".pdf",
        upload_status="Completed",
        upload_type="user",
        filesize=410484,
        sender_id="himanshu.gupta_@digite.com",
        bot=bot,
        timestamp=datetime.utcnow(),
        media_url="https://upload-doc-poc.s3.amazonaws.com/user_media/682323a603ec3be7dcaa75bc/himanshu.gt_digite.com_0196c9efbf547b81a66ba2af7b72d5ba_Upload_Download Data.pdf",
        output_filename="user_media/682323a603ec3be7dcaa75bc/himanshu.gupta_digite.com_0196c9efbf547b81a66ba2af7b72d5ba_Upload_Download Data.pdf",
    ).save()

    BotSettings(
        bot=bot,
        user="himanshu.gupta_@digite.com",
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

    mock_get_buffer.return_value = (
        io.BytesIO(b"%PDF-1.4 mock content"),
        "Upload_Download Data.pdf",
        ".pdf",
    )

    responses.add(
        responses.POST,
        "https://waba-v2.360dialog.io/media",
        json={"id": expected_external_media_id},
        status=200,
        content_type="application/json"
    )

    source_code = '''
        external_media_id = upload_media_to_bsp("test_bot", "360dialog", "0196c9efbf547b81a66ba2af7b72d5aa")
        bot_response = external_media_id
        '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    bot_response = data['body']['bot_response']
    assert data['statusCode'] == 200
    assert data['statusDescription'] == '200 OK'
    assert bot_response == "abc123"
    UserMediaData.objects().delete()
    BotSettings.objects().delete()
    Channels.objects().delete()


@pytest.mark.asyncio
@responses.activate
@patch("kairon.shared.chat.user_media.UserMedia.get_media_content_buffer")
def test_pyscript_handler_for_upload_media_media_not_found(mock_get_buffer):
    expected_external_media_id = "abc123"

    mock_get_buffer.return_value = (
        io.BytesIO(b"%PDF-1.4 mock content"),
        "Upload_Download Data.pdf",
        ".pdf",
    )

    responses.add(
        responses.POST,
        "https://waba-v2.360dialog.io/media",
        json={"id": expected_external_media_id},
        status=200,
        content_type="application/json"
    )

    source_code = '''
            external_media_id = upload_media_to_bsp("test_bot", "360dialog", "0196c9efbf547b81a66ba2af7b72d5aa")
            bot_response = external_media_id
            '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)

    assert data['statusCode'] == 422
    assert data['statusDescription'] == '200 OK'
    assert data['isBase64Encoded'] is False
    assert data['headers'] == {
        'Content-Type': 'application/json; charset=utf-8'
    }

    expected_error = (
        'Script execution error: UserMediaData not found for media_id: '
        '0196c9efbf547b81a66ba2af7b72d5aa'
    )
    assert expected_error in data['body']


@pytest.mark.asyncio
@responses.activate
@patch("kairon.shared.chat.user_media.UserMedia.get_media_content_buffer")
def test_pyscript_handler_for_upload_media_channel_not_configured(mock_get_buffer):
    expected_external_media_id = "abc123"
    bot = "test_bot"

    UserMediaData(
        media_id="0196c9efbf547b81a66ba2af7b72d5aa",
        filename="Upload_Download Data.pdf",
        extension=".pdf",
        upload_status="Completed",
        upload_type="user",
        filesize=410484,
        sender_id="himanshu.gupta_@digite.com",
        bot=bot,
        timestamp=datetime.utcnow(),
        media_url="https://upload-doc-poc.s3.amazonaws.com/user_media/682323a603ec3be7dcaa75bc/himanshu.gt_digite.com_0196c9efbf547b81a66ba2af7b72d5ba_Upload_Download Data.pdf",
        output_filename="user_media/682323a603ec3be7dcaa75bc/himanshu.gupta_digite.com_0196c9efbf547b81a66ba2af7b72d5ba_Upload_Download Data.pdf",
    ).save()

    mock_get_buffer.return_value = (
        io.BytesIO(b"%PDF-1.4 mock content"),
        "Upload_Download Data.pdf",
        ".pdf",
    )

    responses.add(
        responses.POST,
        "https://waba-v2.360dialog.io/media",
        json={"id": expected_external_media_id},
        status=200,
        content_type="application/json"
    )

    source_code = '''
            external_media_id = upload_media_to_bsp("test_bot", "360dialog", "0196c9efbf547b81a66ba2af7b72d5aa")
            bot_response = external_media_id
            '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)

    try:
        assert data['statusCode'] == 422
        assert data['statusDescription'] == '200 OK'
        assert data['isBase64Encoded'] is False
        assert data['headers'] == {
            'Content-Type': 'application/json; charset=utf-8'
        }

        expected_error = (
            f"Script execution error: Channel config not found for bot: {bot}, "
            "connector_type: whatsapp, bsp_type: 360dialog"
        )
        assert expected_error in data['body']
    finally:
        UserMediaData.objects(bot=bot).delete()

@pytest.mark.asyncio
@responses.activate
@patch("kairon.shared.chat.user_media.UserMedia.get_media_content_buffer")
def test_pyscript_handler_for_upload_media_access_token_not_found(mock_get_buffer):
    expected_external_media_id = "abc123"
    bot = "test_bot"

    UserMediaData(
        media_id="0196c9efbf547b81a66ba2af7b72d5aa",
        filename="Upload_Download Data.pdf",
        extension=".pdf",
        upload_status="Completed",
        upload_type="user",
        filesize=410484,
        sender_id="himanshu.gupta_@digite.com",
        bot=bot,
        timestamp=datetime.utcnow(),
        media_url="https://upload-doc-poc.s3.amazonaws.com/user_media/682323a603ec3be7dcaa75bc/himanshu.gt_digite.com_0196c9efbf547b81a66ba2af7b72d5ba_Upload_Download Data.pdf",
        output_filename="user_media/682323a603ec3be7dcaa75bc/himanshu.gupta_digite.com_0196c9efbf547b81a66ba2af7b72d5ba_Upload_Download Data.pdf",
    ).save()

    BotSettings(
        bot=bot,
        user="himanshu.gupta_@digite.com",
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

    mock_get_buffer.return_value = (
        io.BytesIO(b"%PDF-1.4 mock content"),
        "Upload_Download Data.pdf",
        ".pdf",
    )

    responses.add(
        responses.POST,
        "https://waba-v2.360dialog.io/media",
        json={"id": expected_external_media_id},
        status=200,
        content_type="application/json"
    )

    source_code = '''
            external_media_id = upload_media_to_bsp("test_bot", "360dialog", "0196c9efbf547b81a66ba2af7b72d5aa")
            bot_response = external_media_id
            '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)

    try:
        assert data['statusCode'] == 422
        assert data['statusDescription'] == '200 OK'
        assert data['isBase64Encoded'] is False
        assert data['headers'] == {
            'Content-Type': 'application/json; charset=utf-8'
        }
        assert (
                'Script execution error: API key (access token) not found in channel config'
                in data['body']
        )
    finally:
        UserMediaData.objects(bot=bot).delete()
        BotSettings.objects(bot=bot).delete()
        Channels.objects(bot=bot).delete()

@pytest.mark.asyncio
@responses.activate
@patch("kairon.shared.chat.user_media.UserMedia.get_media_content_buffer")
def test_pyscript_handler_for_upload_media_file_stream_not_found(mock_get_buffer):
    expected_external_media_id = "abc123"
    bot = "test_bot"

    UserMediaData(
        media_id="0196c9efbf547b81a66ba2af7b72d5aa",
        filename="Upload_Download Data.pdf",
        extension=".pdf",
        upload_status="Completed",
        upload_type="user",
        filesize=410484,
        sender_id="himanshu.gupta@digite.com",
        bot="test_bot",
        timestamp=datetime.utcnow(),
        media_url="https://upload-doc-poc.s3.amazonaws.com/user_media/682323a603ec3be7dcaa75bc/himanshu.gt_digite.com_0196c9efbf547b81a66ba2af7b72d5ba_Upload_Download Data.pdf",
        output_filename="user_media/682323a603ec3be7dcaa75bc/himanshu.gupta_digite.com_0196c9efbf547b81a66ba2af7b72d5ba_Upload_Download Data.pdf",
    ).save()

    BotSettings(
        bot=bot,
        user="himanshu.gupta_@digite.com",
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

    responses.add(
        responses.POST,
        "https://waba-v2.360dialog.io/media",
        json={"id": expected_external_media_id},
        status=200,
        content_type="application/json"
    )

    source_code = '''
            external_media_id = upload_media_to_bsp("test_bot", "360dialog", "0196c9efbf547b81a66ba2af7b72d5aa")
            bot_response = external_media_id
            '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)

    try:
        assert data['statusCode'] == 422
        assert data['statusDescription'] == '200 OK'
        assert data['isBase64Encoded'] is False
        assert data['headers'] == {
            'Content-Type': 'application/json; charset=utf-8'
        }
        assert 'Script execution error: File stream not found' in data['body']
    finally:
        UserMediaData.objects(bot=bot).delete()
        BotSettings.objects(bot=bot).delete()
        Channels.objects(bot=bot).delete()


@pytest.mark.asyncio
@responses.activate
@patch("kairon.shared.chat.user_media.UserMedia.get_media_content_buffer")
def test_pyscript_handler_for_upload_media_360dialog_upload_failed(mock_get_buffer):
    bot = "test_bot"

    UserMediaData(
        media_id="0196c9efbf547b81a66ba2af7b72d5aa",
        filename="Upload_Download Data.pdf",
        extension=".pdf",
        upload_status="Completed",
        upload_type="user",
        filesize=410484,
        sender_id="himanshu.gupta@digite.com",
        bot="test_bot",
        timestamp=datetime.utcnow(),
        media_url="https://upload-doc-poc.s3.amazonaws.com/user_media/682323a603ec3be7dcaa75bc/himanshu.gt_digite.com_0196c9efbf547b81a66ba2af7b72d5ba_Upload_Download Data.pdf",
        output_filename="user_media/682323a603ec3be7dcaa75bc/himanshu.gupta_digite.com_0196c9efbf547b81a66ba2af7b72d5ba_Upload_Download Data.pdf",
    ).save()

    BotSettings(
        bot=bot,
        user="himanshu.gupta_@digite.com",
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

    mock_get_buffer.return_value = (
        io.BytesIO(b"%PDF-1.4 mock content"),
        "Upload_Download Data.pdf",
        ".pdf",
    )

    responses.add(
        responses.POST,
        "https://waba-v2.360dialog.io/media",
        body="Failure Test Case Simulation",
        status=400,
        content_type="application/json"
    )

    source_code = '''
        external_media_id = upload_media_to_bsp("test_bot", "360dialog", "0196c9efbf547b81a66ba2af7b72d5aa")
        bot_response = external_media_id
        '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)

    try:
        assert data['statusCode'] == 422
        assert data['statusDescription'] == '200 OK'
        assert data['isBase64Encoded'] is False
        assert data['headers'] == {
            'Content-Type': 'application/json; charset=utf-8'
        }
        assert 'Script execution error: Failure Test Case Simulation' in data['body']
    finally:
        UserMediaData.objects(bot=bot).delete()
        BotSettings.objects(bot=bot).delete()
        Channels.objects(bot=bot).delete()


@pytest.mark.asyncio
@responses.activate
@patch("kairon.shared.chat.user_media.UserMedia.get_media_content_buffer")
def test_pyscript_handler_for_upload_media_legacy_360dialog_alias_success(mock_get_buffer):
    expected_external_media_id = "abc123"
    bot = "test_bot"

    UserMediaData(
        media_id="0196c9efbf547b81a66ba2af7b72d5aa",
        filename="Upload_Download Data.pdf",
        extension=".pdf",
        upload_status="Completed",
        upload_type="user",
        filesize=410484,
        sender_id="himanshu.gupta_@digite.com",
        bot=bot,
        timestamp=datetime.utcnow(),
        media_url="https://upload-doc-poc.s3.amazonaws.com/user_media/test/test.pdf",
        output_filename="user_media/test/test.pdf",
    ).save()

    BotSettings(
        bot=bot,
        user="himanshu.gupta_@digite.com",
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

    mock_get_buffer.return_value = (
        io.BytesIO(b"%PDF-1.4 mock content"),
        "Upload_Download Data.pdf",
        ".pdf",
    )

    responses.add(
        responses.POST,
        "https://waba-v2.360dialog.io/media",
        json={"id": expected_external_media_id},
        status=200,
        content_type="application/json"
    )

    source_code = '''
        external_media_id = upload_media_to_360dialog("test_bot", "360dialog", "0196c9efbf547b81a66ba2af7b72d5aa")
        bot_response = external_media_id
        '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': 'test',
                  'slot': {},
                  'intent': 'test'
                  }
             }
    try:
        data = CallbackUtility.pyscript_handler(event, None)

        assert data['statusCode'] == 200
        assert data['body']['bot_response'] == expected_external_media_id
    finally:
        UserMediaData.objects(bot=bot).delete()
        BotSettings.objects(bot=bot).delete()
        Channels.objects(bot=bot).delete()


def test_pyscript_handler_for_decrypt_request_success():
    source_code = '''
        request_body = {
            "encrypted_flow_data":"frFiM1lZY7G1Z8mWfNyOGiMlKWNchq2enKn7dh5AEG8O+ehfOomnri3ETNumsW/16ExT8V+6FSWAAtHJtWSN6cJWLMDuqYxHwde9RYAzIHhmhqt8b0X28MGowIGc3/PTj5cuFoxtxZgh6+4i/+2/eX4f8Zul0z4n41BqPOHzDrGaHxJpdytjLGfgWwcg38GxRpU7DKTvJxrGnNmpzqaV1FWFR+J0iXBi+NW5gdBKi3SGq3ScFkE89Trx/ZZGWuy/XW7I24PiL0I0cbGhh4UtBegJlblmA44lOM/CMMswIb6G4Yk9WjsCKddVxz6LeCJx5bUSrEGzcDM/A8FrnDrrfiY8j8SSLJMCfixW",
            "encrypted_aes_key": "EspHuQs4dUOGh++ZoLRM54yRf2eghH2kPyI6YT8U8WgPP8L7eYZxZOVN2O6LAglGlt6yi8jGaDgdIKwmtNbr7ceaQiwHE+hxpiG6xzLiceSonn0ZSx2GVRHp6kvkn4kADWQypvfmOPizvJ5saGf7Lsep0Krh50vJ//HuYNK7MQUz7B2wpSRa+iI1/TaHjZMFHF1Fo31YHDXwdwb3A+7hToIfYy9mdqycPvbqqgVBxJ8WvgUzz/+Am05URQaUfw+jxxqonIYjZrmbCO4zkmAVO9EYQ/Xtli0e0iZtabqy7ePO2mSt8qgkyRrAgFkrSRobq7vxuOOmgAcYm498JKScAw==",
            "initial_vector": "Gi/cmYgQJXQ0AWpo0M5X5w=="
        }

        private_key_pem = """-----BEGIN RSA PRIVATE KEY-----
        MIIEpAIBAAKCAQEAtABM+j40C3PwaKKrOScmbzkXs30OcACwlEP916N3gnQScFsH
        xbyKUP8xUd+KxvzljpXUwNcL8qLBPsgkXxS5jhe58tW9QV4dgddt7HBTMh3Qiv9y
        4h8Yp/gAEU/g0R1LSeNgm800vGrmeSe1TpciNoMMoAsAKosTcGNJ+ISh2WZk4NK+
        s9o/Dt6X1Ww51LX2NvTzsgGlNNb5iIqQbFQhGD9LnJfYbqkuEDukaBKoEVM8857E
        YugyJvq+pjVtg46p75wKZBUaAUxLyAp7NQiTZfPt2nWuRTa0xTKYaqV3fsWKNSJa
        w8iWt9v0TZV0WPfk3AybzGDKrU5UkDftlNw13QIDAQABAoIBAB1TYDcz66xDARO3
        DuDSm00rFsywDupZ/mrFcgWQFRAso3VpK0jAqSM9lFYzrosxWCAFEqKxVnm7IPM+
        zcgs2vdGr82bm4gbEoEdLUREX5WObHO83wVujgiNm8s2QZkoJeQ9lneDtPgOjYqH
        GN+bOWB6tNOdPzNvMaVRk9NYnnrJ0O3FzBOhYw3cl3sfXXLOHvP/cEHqRySX2NJE
        /wdM3C4CcsKvMh1GRiJzJXI+d4yAwJ9lmer3A4vK5cU1bOIRrzvU/JHddF76e0Q5
        8Hmm/CIrEAxFFf1v3JdHgyKyOe0KexDb09VFwnZTinHFHy/mMSpH5nFArHX8sO1d
        jcSrZBECgYEA6SBxp8POQH29k78soHPLkV7HewUeO09JuvSmh4SN4imn6o5zLPIm
        GT5M//85OCIfqHkKcpnSUyFDZy6BeyI2mARjY6mqU4mY5PY7cESwEOjC4OanzC6O
        KGXYQ1XQnq+qP0Oe38dpYgMSE4N36Dqgj68FNZDgVNKG3/jzsVwf4XECgYEAxal5
        /53W29NOSW1NwunM1MAk4byS7JN8xlux5LTHmE/8UYiRG2uHDryZP1iyjYQIV4WP
        pH7vROt80HFpFDFdsngZqIxGN8ZXHgjoOxxhBsMZ/gZy0j7k3y7UGoO07Pdy5jYR
        9FbKOuVgVZUJV6h3Ciq+XMnDCYUuLv4Z2RxQZS0CgYEAuFqxxktvpUxKSLZboh8w
        EitzcHNhruFKmw+xSWWnlfv/D9vKdPag7kF4PtEj/KHvixj9DBdcXeTmGoiKWEd8
        CMcfmcaoLRuYzydxZZzL5vNKePOuKid+v6+aT9Vi/rpH1XOyBaD6U0m+V7QVdI44
        PqfXZL7GyA0cH64NeGozw+ECgYEAvqAnjCHI6M/snFvRtryMUlHMP/gBKi9DEnm0
        IoFGTNo22NsANpWI9ulkUfdUm65N7TpdwaK5VppVESGO2W6Skl/JPwepYHjj449r
        iDZiTIc0Ngw6CBGn4KXk4H1Mq4wpP2O+BQr+lbZJJcBJ9kP+Kcv3Mr1SX4gVdjSQ
        8RWhYzECgYAkv/C9mw8Cpxiymut3pvFkG+23ajlLXUa8xtHHcS1VO3JJX9MHPmzU
        XXKh1F2rEYtq6DIU8Y9ppbLZC9mh2T9VNL/Zxz8VoSQb6gampPoig0CFNvhTszhw
        f3KNyeUpI8pQXdf8MbjeluH9Zrto/HlxAYROVwhHmRCfTecWrwasXA==
        -----END RSA PRIVATE KEY-----
        """

        resp = decrypt_request(request_body, private_key_pem)
        bot_response = resp
        '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    bot_response = data['body']['bot_response']
    assert data['statusCode'] == 200
    assert data['statusDescription'] == '200 OK'
    assert bot_response == {
        'decryptedBody': {
            'data': {
                'department': 'home',
                'location': '3',
                'date': '2024-01-03',
                'time': '11:30',
                'name': 'dsa',
                'email': 'fsd@fsd.cds',
                'phone': '84512',
                'more_details': 'sdfa'
            },
            'flow_token': 'flows-builder-f174c96d',
            'screen': 'SUMMARY',
            'action': 'data_exchange',
            'version': '3.0'
        },
        'aesKeyBuffer': b'\xbb\xccV\x98\xb2\xe8A\xb2\xe6j\xd8ob\x17\xa6\xeb',
        'initialVectorBuffer': b'\x1a/\xdc\x99\x88\x10%t4\x01jh\xd0\xceW\xe7'
    }


def test_pyscript_handler_for_decrypt_request_missing_fields():
    source_code = '''
        request_body = {
            "encrypted_flow_data":"frFiM1lZY7G1Z8mWfNyOGiMlKWNchq2enKn7dh5AEG8O+ehfOomnri3ETNumsW/16ExT8V+6FSWAAtHJtWSN6cJWLMDuqYxHwde9RYAzIHhmhqt8b0X28MGowIGc3/PTj5cuFoxtxZgh6+4i/+2/eX4f8Zul0z4n41BqPOHzDrGaHxJpdytjLGfgWwcg38GxRpU7DKTvJxrGnNmpzqaV1FWFR+J0iXBi+NW5gdBKi3SGq3ScFkE89Trx/ZZGWuy/XW7I24PiL0I0cbGhh4UtBegJlblmA44lOM/CMMswIb6G4Yk9WjsCKddVxz6LeCJx5bUSrEGzcDM/A8FrnDrrfiY8j8SSLJMCfixW",
            "encrypted_aes_key": "EspHuQs4dUOGh++ZoLRM54yRf2eghH2kPyI6YT8U8WgPP8L7eYZxZOVN2O6LAglGlt6yi8jGaDgdIKwmtNbr7ceaQiwHE+hxpiG6xzLiceSonn0ZSx2GVRHp6kvkn4kADWQypvfmOPizvJ5saGf7Lsep0Krh50vJ//HuYNK7MQUz7B2wpSRa+iI1/TaHjZMFHF1Fo31YHDXwdwb3A+7hToIfYy9mdqycPvbqqgVBxJ8WvgUzz/+Am05URQaUfw+jxxqonIYjZrmbCO4zkmAVO9EYQ/Xtli0e0iZtabqy7ePO2mSt8qgkyRrAgFkrSRobq7vxuOOmgAcYm498JKScAw==",
        }

        private_key_pem = """-----BEGIN RSA PRIVATE KEY-----
        MIIEpAIBAAKCAQEAtABM+j40C3PwaKKrOScmbzkXs30OcACwlEP916N3gnQScFsH
        xbyKUP8xUd+KxvzljpXUwNcL8qLBPsgkXxS5jhe58tW9QV4dgddt7HBTMh3Qiv9y
        4h8Yp/gAEU/g0R1LSeNgm800vGrmeSe1TpciNoMMoAsAKosTcGNJ+ISh2WZk4NK+
        s9o/Dt6X1Ww51LX2NvTzsgGlNNb5iIqQbFQhGD9LnJfYbqkuEDukaBKoEVM8857E
        YugyJvq+pjVtg46p75wKZBUaAUxLyAp7NQiTZfPt2nWuRTa0xTKYaqV3fsWKNSJa
        w8iWt9v0TZV0WPfk3AybzGDKrU5UkDftlNw13QIDAQABAoIBAB1TYDcz66xDARO3
        DuDSm00rFsywDupZ/mrFcgWQFRAso3VpK0jAqSM9lFYzrosxWCAFEqKxVnm7IPM+
        zcgs2vdGr82bm4gbEoEdLUREX5WObHO83wVujgiNm8s2QZkoJeQ9lneDtPgOjYqH
        GN+bOWB6tNOdPzNvMaVRk9NYnnrJ0O3FzBOhYw3cl3sfXXLOHvP/cEHqRySX2NJE
        /wdM3C4CcsKvMh1GRiJzJXI+d4yAwJ9lmer3A4vK5cU1bOIRrzvU/JHddF76e0Q5
        8Hmm/CIrEAxFFf1v3JdHgyKyOe0KexDb09VFwnZTinHFHy/mMSpH5nFArHX8sO1d
        jcSrZBECgYEA6SBxp8POQH29k78soHPLkV7HewUeO09JuvSmh4SN4imn6o5zLPIm
        GT5M//85OCIfqHkKcpnSUyFDZy6BeyI2mARjY6mqU4mY5PY7cESwEOjC4OanzC6O
        KGXYQ1XQnq+qP0Oe38dpYgMSE4N36Dqgj68FNZDgVNKG3/jzsVwf4XECgYEAxal5
        /53W29NOSW1NwunM1MAk4byS7JN8xlux5LTHmE/8UYiRG2uHDryZP1iyjYQIV4WP
        pH7vROt80HFpFDFdsngZqIxGN8ZXHgjoOxxhBsMZ/gZy0j7k3y7UGoO07Pdy5jYR
        9FbKOuVgVZUJV6h3Ciq+XMnDCYUuLv4Z2RxQZS0CgYEAuFqxxktvpUxKSLZboh8w
        EitzcHNhruFKmw+xSWWnlfv/D9vKdPag7kF4PtEj/KHvixj9DBdcXeTmGoiKWEd8
        CMcfmcaoLRuYzydxZZzL5vNKePOuKid+v6+aT9Vi/rpH1XOyBaD6U0m+V7QVdI44
        PqfXZL7GyA0cH64NeGozw+ECgYEAvqAnjCHI6M/snFvRtryMUlHMP/gBKi9DEnm0
        IoFGTNo22NsANpWI9ulkUfdUm65N7TpdwaK5VppVESGO2W6Skl/JPwepYHjj449r
        iDZiTIc0Ngw6CBGn4KXk4H1Mq4wpP2O+BQr+lbZJJcBJ9kP+Kcv3Mr1SX4gVdjSQ
        8RWhYzECgYAkv/C9mw8Cpxiymut3pvFkG+23ajlLXUa8xtHHcS1VO3JJX9MHPmzU
        XXKh1F2rEYtq6DIU8Y9ppbLZC9mh2T9VNL/Zxz8VoSQb6gampPoig0CFNvhTszhw
        f3KNyeUpI8pQXdf8MbjeluH9Zrto/HlxAYROVwhHmRCfTecWrwasXA==
        -----END RSA PRIVATE KEY-----
        """

        resp = decrypt_request(request_body, private_key_pem)
        bot_response = resp
        '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    assert data['statusCode'] == 422
    assert data['statusDescription'] == '200 OK'
    assert data['isBase64Encoded'] is False
    assert data['headers'] == {
        'Content-Type': 'application/json; charset=utf-8'
    }

    assert (
            'decryption failed-Missing required encrypted data fields'
            in data['body']
    )


def test_pyscript_handler_for_encrypt_response_success():
    source_code = '''
        response_body = {
            "APPOINTMENT": {
                "screen": "APPOINTMENT",
                "data": {
                    "department": [
                        {"id": "shopping", "title": "Shopping & Groceries"},
                        {"id": "clothing", "title": "Clothing & Apparel"},
                        {"id": "home", "title": "Home Goods & Decor"},
                        {"id": "electronics", "title": "Electronics & Appliances"},
                        {"id": "beauty", "title": "Beauty & Personal Care"},
                    ]
                }
            }
        }        
        aes_key_buffer = bytes.fromhex("bbcc5698b2e841b2e66ad86f6217a6eb")
        initial_vector_buffer = bytes.fromhex("1a2fdc998810257434016a68d0ce57e7")

        encrypted_data = encrypt_response(response_body, aes_key_buffer, initial_vector_buffer)
        bot_response = encrypted_data
        '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    assert data["statusCode"] == 200
    assert data["statusDescription"] == "200 OK"
    assert data["isBase64Encoded"] is False
    assert data["headers"]["Content-Type"] == "application/json; charset=utf-8"

    assert data["body"]["aes_key_buffer"] == b'\xbb\xccV\x98\xb2\xe8A\xb2\xe6j\xd8ob\x17\xa6\xeb'
    assert data["body"]["initial_vector_buffer"] == b'\x1a/\xdc\x99\x88\x10%t4\x01jh\xd0\xceW\xe7'

    assert "encrypted_data" in data["body"]
    assert "bot_response" in data["body"]
    assert data["body"]["encrypted_data"] == data["body"]["bot_response"]


def test_pyscript_handler_for_encrypt_response_missing_aes_key_buffer():
    source_code = '''
        response_body = {
            "APPOINTMENT": {
                "screen": "APPOINTMENT",
                "data": {
                    "department": [
                        {"id": "shopping", "title": "Shopping & Groceries"},
                        {"id": "clothing", "title": "Clothing & Apparel"},
                        {"id": "home", "title": "Home Goods & Decor"},
                        {"id": "electronics", "title": "Electronics & Appliances"},
                        {"id": "beauty", "title": "Beauty & Personal Care"},
                    ]
                }
            }
        }        
        aes_key_buffer = None
        initial_vector_buffer = bytes.fromhex("1a2fdc998810257434016a68d0ce57e7")

        encrypted_data = encrypt_response(response_body, aes_key_buffer, initial_vector_buffer)
        bot_response = encrypted_data
        '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    assert data['statusCode'] == 422
    assert data['statusDescription'] == '200 OK'
    assert data['isBase64Encoded'] is False
    assert data['headers'] == {
        'Content-Type': 'application/json; charset=utf-8'
    }

    body = data['body']
    assert 'encryption failed-AES key cannot be None' in body


def test_pyscript_handler_for_encrypt_response_missing_initial_vector_buffer():
    source_code = '''
        response_body = {
            "APPOINTMENT": {
                "screen": "APPOINTMENT",
                "data": {
                    "department": [
                        {"id": "shopping", "title": "Shopping & Groceries"},
                        {"id": "clothing", "title": "Clothing & Apparel"},
                        {"id": "home", "title": "Home Goods & Decor"},
                        {"id": "electronics", "title": "Electronics & Appliances"},
                        {"id": "beauty", "title": "Beauty & Personal Care"},
                    ]
                }
            }
        }
        aes_key_buffer = bytes.fromhex("bbcc5698b2e841b2e66ad86f6217a6eb")
        initial_vector_buffer = None

        encrypted_data = encrypt_response(response_body, aes_key_buffer, initial_vector_buffer)
        bot_response = encrypted_data
        '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    assert data['statusCode'] == 422
    assert data['statusDescription'] == '200 OK'
    assert data['isBase64Encoded'] is False
    assert data['headers'] == {
        'Content-Type': 'application/json; charset=utf-8'
    }

    body = data['body']
    assert 'encryption failed-Initialization vector (IV) cannot be None' in body


@patch("kairon.shared.callback.data_objects.CallbackData.save", MagicMock())
@patch("kairon.shared.callback.data_objects.CallbackConfig.get_auth_token",
       MagicMock(return_value=("auth_token", False)))
def test_pyscript_handler_create_callback():
    data = {
        "name": "test_action",
        "callback_name": "test_callback",
        "bot": "test_bot",
        "sender_id": "sender_123",
        "channel": "test_channel",
        "metadata": {}
    }
    url = CallbackScriptUtility.create_callback(**data)
    assert "/callback/d" in url
    assert "/auth_token" in url


@patch("kairon.shared.callback.data_objects.CallbackData.save", MagicMock())
@patch("kairon.shared.callback.data_objects.CallbackConfig.get_auth_token",
       MagicMock(return_value=("auth_token", True)))
def test_pyscript_handler_create_callback_standalone():
    data = {
        "name": "test_action",
        "callback_name": "test_callback",
        "bot": "test_bot",
        "sender_id": "sender_123",
        "channel": "test_channel",
        "metadata": {}
    }
    identifier = CallbackScriptUtility.create_callback(**data)
    assert bool(re.fullmatch(r"[0-9a-f]{12}7[0-9a-f]{3}[89ab][0-9a-f]{15}", identifier, re.IGNORECASE))
    assert len(identifier) == 32
    assert not "/callback/d" in identifier


def test_pyscript_handler_create_callback_in_pyscript():
    CallbackConfig.create_entry(bot='test_bot', name='callback_py_1', pyscript_code='bot_response="hello world"')
    source_code = '''
    bot_response = create_callback('callback_py_1', {'name': 'spandan', 'age': 20})
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot',
                  'sender_id': '917506075263',
                  'channel': 'whatsapp',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    assert data['statusCode'] == 200
    bot_response = data['body']['bot_response']
    assert "/callback/d" in bot_response
    assert len(bot_response) > 32
    CallbackConfig.objects(bot='test_bot', name='callback_py_1').delete()


@patch("kairon.shared.callback.data_objects.CallbackData.create_entry")
def test_create_callback_defaults_name_to_callback_name(mock_create_entry):

    mock_create_entry.return_value = ("http://callback.url", "test-id", False)

    callback_name = "my_callback"
    data = {
        "callback_name": callback_name,
        "metadata": {},
        "bot": "test_bot",
        "sender_id": "sender_123",
        "channel": "test_channel",
    }

    CallbackScriptUtility.create_callback(**data)
    mock_create_entry.assert_called_once()
    args, kwargs = mock_create_entry.call_args

    assert kwargs["name"] == callback_name


@patch("kairon.shared.callback.data_objects.CallbackData.create_entry")
def test_create_callback_passing_name_to_callback_name(mock_create_entry):
    mock_create_entry.return_value = ("http://callback.url", "test-id", False)

    callback_name = "my_callback"
    data = {
        "callback_name": callback_name,
        "metadata": {},
        "bot": "test_bot",
        "sender_id": "sender_123",
        "channel": "test_channel",
        "name":"ganesh"
    }

    CallbackScriptUtility.create_callback(**data)
    mock_create_entry.assert_called_once()
    args, kwargs = mock_create_entry.call_args
    assert kwargs["name"] != callback_name

@patch("kairon.shared.callback.data_objects.CallbackData.create_entry")
def test_create_callback_raises_if_callback_name_missing(mock_create_entry):
    data = {
        "callback_name": None,
        "metadata": {},
        "bot": "test_bot",
        "sender_id": "sender_123",
        "channel": "test_channel",
    }

    with pytest.raises(AppException) as excinfo:
        CallbackScriptUtility.create_callback(**data)

    assert "'callback name' must be provided and cannot be empty" in str(excinfo.value)
    mock_create_entry.assert_not_called()



def test_pyscript_handler_create_callback_in_pyscript_standalone():
    CallbackConfig.create_entry(bot='test_bot',
                                name='callback_py_1',
                                pyscript_code='bot_response="hello world"',
                                standalone=True,
                                standalone_id_path='id')
    source_code = '''
    bot_response = create_callback('callback_py_1', {'name': 'spandan', 'age': 20})
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot',
                  'sender_id': '917506075263',
                  'channel': 'whatsapp',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.pyscript_handler(event, None)
    assert data['statusCode'] == 200
    bot_response = data['body']['bot_response']
    assert not "/callback/d" in bot_response
    assert len(bot_response) == 32

    def is_hex(s: str) -> bool:
        try:
            int(s, 16)
            return True
        except ValueError:
            return False

    assert is_hex(bot_response)
    CallbackConfig.objects(bot='test_bot', name='callback_py_1').delete()


def test_trigger_email():
    with patch("kairon.shared.pyscript.callback_pyscript_utils.SMTP", autospec=True) as mock:
        content_type = "html"
        to_email = "test@demo.com"
        subject = "Test"
        body = "Test"
        smtp_url = "localhost"
        smtp_port = 293
        sender_email = "dummy@test.com"
        smtp_password = "test"
        smtp_userid = None
        tls = False

        CallbackScriptUtility.trigger_email(
            [to_email],
            subject,
            body,
            content_type=content_type,
            smtp_url=smtp_url,
            smtp_port=smtp_port,
            sender_email=sender_email,
            smtp_userid=smtp_userid,
            smtp_password=smtp_password,
            tls=tls,
        )

        mbody = MIMEText(body, content_type)
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = sender_email
        msg["To"] = to_email
        msg.attach(mbody)

        name, args, kwargs = mock.method_calls.pop(0)
        assert name == "().connect"
        assert {} == kwargs

        host, port = args
        assert host == smtp_url
        assert port == port

        name, args, kwargs = mock.method_calls.pop(0)
        assert name == "().login"
        assert {} == kwargs

        from_email, password = args
        assert from_email == sender_email
        assert password == smtp_password

        name, args, kwargs = mock.method_calls.pop(0)
        assert name == "().sendmail"
        assert {} == kwargs

        assert args[0] == sender_email
        assert args[1] == [to_email]
        assert str(args[2]).__contains__(subject)
        assert str(args[2]).__contains__(body)


def test_trigger_email_tls():
    with patch("kairon.shared.pyscript.callback_pyscript_utils.SMTP", autospec=True) as mock:
        content_type = "html"
        to_email = "test@demo.com"
        subject = "Test"
        body = "Test"
        smtp_url = "localhost"
        smtp_port = 293
        sender_email = "dummy@test.com"
        smtp_password = "test"
        smtp_userid = None
        tls = True

        CallbackScriptUtility.trigger_email(
            [to_email],
            subject,
            body,
            content_type=content_type,
            smtp_url=smtp_url,
            smtp_port=smtp_port,
            sender_email=sender_email,
            smtp_userid=smtp_userid,
            smtp_password=smtp_password,
            tls=tls,
        )

        name, args, kwargs = mock.method_calls.pop(0)
        assert name == "().connect"
        assert {} == kwargs

        host, port = args
        assert host == smtp_url
        assert port == port

        name, args, kwargs = mock.method_calls.pop(0)
        assert name == "().starttls"
        assert {} == kwargs

        name, args, kwargs = mock.method_calls.pop(0)
        assert name == "().login"
        assert {} == kwargs

        from_email, password = args
        assert from_email == sender_email
        assert password == smtp_password

        name, args, kwargs = mock.method_calls.pop(0)
        assert name == "().sendmail"
        assert {} == kwargs

        assert args[0] == sender_email
        assert args[1] == [to_email]
        assert str(args[2]).__contains__(subject)
        assert str(args[2]).__contains__(body)


def test_trigger_email_using_smtp_userid():
    with patch("kairon.shared.pyscript.callback_pyscript_utils.SMTP", autospec=True) as mock:
        content_type = "html"
        to_email = "test@demo.com"
        subject = "Test"
        body = "Test"
        smtp_url = "localhost"
        smtp_port = 293
        sender_email = "dummy@test.com"
        smtp_password = "test"
        smtp_userid = "test_user"
        tls = True

        CallbackScriptUtility.trigger_email(
            [to_email],
            subject,
            body,
            content_type=content_type,
            smtp_url=smtp_url,
            smtp_port=smtp_port,
            sender_email=sender_email,
            smtp_userid=smtp_userid,
            smtp_password=smtp_password,
            tls=tls,
        )

        name, args, kwargs = mock.method_calls.pop(0)
        assert name == "().connect"
        assert {} == kwargs

        host, port = args
        assert host == smtp_url
        assert port == port

        name, args, kwargs = mock.method_calls.pop(0)
        assert name == "().starttls"
        assert {} == kwargs

        name, args, kwargs = mock.method_calls.pop(0)
        assert name == "().login"
        assert {} == kwargs

        from_email, password = args
        assert from_email == smtp_userid
        assert password == smtp_password

        name, args, kwargs = mock.method_calls.pop(0)
        assert name == "().sendmail"
        assert {} == kwargs

        assert args[0] == sender_email
        assert args[1] == [to_email]
        assert str(args[2]).__contains__(subject)
        assert str(args[2]).__contains__(body)

@pytest.fixture
def smtp_config():
    cfg = MagicMock()
    cfg.to_mongo.return_value.to_dict.return_value = {
        "smtp_url": "smtp.gmail.com",
        "smtp_port": 587,
        "tls": True,
        "smtp_userid": {"value": "user@example.com"},
        "smtp_password": {"value": "password123"}
    }
    return cfg

@responses.activate
def test_send_email_direct(smtp_config):
    with patch.object(
        EmailActionConfig, "objects",
        return_value=MagicMock(first=MagicMock(return_value=smtp_config))
    ) as mock_objects, \
         patch.object(CallbackScriptUtility, "trigger_email") as mock_trigger_email:

        CallbackScriptUtility.send_email(
            email_action="send_mail",
            from_email="from@example.com",
            to_email="to@example.com",
            subject="Test Subject",
            body="Test Body",
            bot="bot123"
        )

        mock_objects.assert_called_once_with(bot="bot123", action_name="send_mail")
        mock_trigger_email.assert_called_once_with(
            email=["to@example.com"],
            subject="Test Subject",
            body="Test Body",
            smtp_url="smtp.gmail.com",
            smtp_port=587,
            sender_email="from@example.com",
            smtp_password="password123",
            smtp_userid="user@example.com",
            tls=True
        )

@responses.activate
def test_send_email_trigger_email_raises(smtp_config):
    """If trigger_email() raises, send_email should let it bubble up."""
    with patch.object(
        EmailActionConfig, "objects",
        return_value=MagicMock(first=MagicMock(return_value=smtp_config))
    ), \
         patch.object(
             CallbackScriptUtility, "trigger_email",
             side_effect=Exception("SMTP down")
         ) as mock_trigger_email:

        with pytest.raises(Exception) as exc:
            CallbackScriptUtility.send_email(
                email_action="send_mail",
                from_email="from@example.com",
                to_email="to@example.com",
                subject="Subject",
                body="Body",
                bot="bot123"
            )
        assert "SMTP down" in str(exc.value)
        mock_trigger_email.assert_called_once()

@responses.activate
def test_send_email_no_config_raises_app_exception():
    """If no EmailActionConfig is found, send_email should raise AppException."""
    action = "nonexistent"
    bot_id = "bot123"

    with patch.object(
        EmailActionConfig, "objects",
        return_value=MagicMock(first=MagicMock(return_value=None))
    ) as mock_objects:
        with pytest.raises(Exception) as exc:
            CallbackScriptUtility.send_email(
                email_action=action,
                from_email="from@example.com",
                to_email="to@example.com",
                subject="Subj",
                body="Body",
                bot=bot_id
            )

        # The exact message raised by your code
        expected_msg = f"Email action '{action}' not configured for bot {bot_id}"
        assert expected_msg == str(exc.value)

        mock_objects.assert_called_once_with(bot=bot_id, action_name=action)

@responses.activate
def test_delete_schedule_job_without_bot_in_main_pyscript():
    server_url = Utility.environment["events"]["server_url"]
    http_url = f"{server_url}/api/events/e8b5a51d4c8a4e6db26e290e5d1d6f94"
    responses.add(
        method=responses.DELETE,
        url=http_url,
        json={"data": "Deleted Successfully", "message": "OK", "success": True, "error_code": 0},
        status=200
    )

    source_code = '''
    # Function to delete the scheduled job (with the adjusted trigger time)
    delete_schedule_job('e8b5a51d4c8a4e6db26e290e5d1d6f94')
    bot_response = "deleted successfully!"
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.main_pyscript_handler(event, None)
    print(data)
    assert data['statusCode'] == 422
    assert "Missing bot id" in data['body']
    assert "Error on Line 3" in data['body']

@responses.activate
def test_delete_schedule_job_in_main_pyscript(monkeypatch):
    import mongomock
    from kairon.events.job_owner import record_job_owner

    database = mongomock.MongoClient()["events"]
    record_job_owner(database, "e8b5a51d4c8a4e6db26e290e5d1d6f94", "test_bot")
    monkeypatch.setattr(
        "kairon.shared.pyscript.shared_pyscript_utils.MongoClient",
        lambda url: type("Client", (), {"get_database": lambda self, name: database})(),
    )
    server_url = Utility.environment["events"]["server_url"]
    http_url = f"{server_url}/api/events/e8b5a51d4c8a4e6db26e290e5d1d6f94"
    responses.add(
        method=responses.DELETE,
        url=http_url,
        json={"data": "Deleted Successfully", "message": "OK", "success": True, "error_code": 0},
        status=200
    )

    source_code = '''
    # Function to delete the scheduled job (with the adjusted trigger time)
    delete_schedule_job('e8b5a51d4c8a4e6db26e290e5d1d6f94')
    bot_response = "deleted successfully!"
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {'bot': 'test_bot'},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.main_pyscript_handler(event, None)
    print(data)
    assert data['body']['bot_response'] == 'deleted successfully!'
    assert data == {
        'statusCode': 200,
        'body': {
            'bot': 'test_bot',
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {'bot': 'test_bot'},
            'intent': 'k_multimedia_msg',
            'bot_response': 'deleted successfully!',
        }
    }


def test_pyscript_handler_for_add_data_in_main_pyscript():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api",
            # "is_secure": ["mobile_number"],
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
            }
        }

    sender_id = "919876543210"

    resp = add_data(sender_id,json_data)
    # resp = get_data("testing_crud_api",sender_id,{"name":"Mahesh", "mobile_number":"7760368805"})
    # resp = delete_data("67aafc787f4e6043f050496e",sender_id)
    # resp = update_data("67aafc787f4e6043f050496e",sender_id,json_data)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {'bot': 'test_bot'},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.main_pyscript_handler(event, None)
    print(data)
    bot_response = data['body']['bot_response']
    pytest.collection_id = bot_response['data']['_id']
    assert data == {
        'statusCode': 200,
        'body': {
            'bot': 'test_bot',
            'sender_id': '919876543210',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {'bot': 'test_bot'},
            'intent': 'k_multimedia_msg',
            'bot_response': bot_response,
            'json_data': {'collection_name': 'testing_crud_api', 'is_secure': [],
                          'data': {'mobile_number': '919876543210', 'name': 'Mahesh'}},
            'resp': bot_response
        }
    }


def test_pyscript_handler_for_add_data_without_bot_in_main_pyscript():
    source_code = '''
    json_data = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "data": {
            "mobile_number": "919876543210",
            "name": "Mahesh",
        }
    }

    sender_id = "919876543210"

    resp = add_data(sender_id, json_data)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)

    event = {
        'source_code': source_code,
        'predefined_objects': {
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg'
        }
    }

    data = CallbackUtility.main_pyscript_handler(event, None)

    assert data['statusCode'] == 422
    assert "Missing bot id" in data['body']
    assert "Error on Line 13" in data['body']


def test_pyscript_handler_for_crud_metadata_in_main_pyscript():
    source_code = '''
        json_data = {
                "collection_name": "testing_crud_api",
                # "is_secure": ["mobile_number"],
                "is_secure": [],
                "data": {
                    "mobile_number": "919876543210",
                    "name": "Mahesh",
                    "aadhar": "29383989838930",
                    "pan": "JJ928392JH",
                    "pincode": 538494
                }
            }

        sender_id = "919876543210"

        resp = add_data(sender_id,json_data)
        resp = get_data("testing_crud_api",sender_id,{"name":"Mahesh", "mobile_number":"919876543210"})
        resp = get_crud_metadata("testing_crud_api", sender_id)
        # resp = delete_data("67aafc787f4e6043f050496e",sender_id)
        # resp = update_data("67aafc787f4e6043f050496e",sender_id,json_data)
        bot_response = resp
        '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {'bot': 'test_bot'},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.main_pyscript_handler(event, None)
    print(data)
    bot_response = data['body']['bot_response']
    print(bot_response)
    assert bot_response['properties'] == {
        'mobile_number': {'type': 'string'},
        'name': {'type': 'string'},
        'aadhar': {'type': 'string'},
        'pan': {'type': 'string'},
        'pincode': {'type': 'integer'}
    }
    assert bot_response['required'] == ['aadhar', 'mobile_number', 'name', 'pan', 'pincode']
    assert data == {
        'statusCode': 200,
        'body': {
            'bot': 'test_bot',
            'sender_id': '919876543210',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {'bot': 'test_bot'},
            'intent': 'k_multimedia_msg',
            'bot_response': bot_response,
            'json_data': {'collection_name': 'testing_crud_api', 'is_secure': [],
                          'data': {'mobile_number': '919876543210', 'name': 'Mahesh', 'aadhar': '29383989838930',
                                   'pan': 'JJ928392JH', 'pincode': 538494}},
            'resp': bot_response
        }
    }


def test_pyscript_handler_for_crud_metadata_without_bot_in_main_pyscript():
    source_code = '''
    json_data = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "data": {
            "mobile_number": "919876543210",
            "name": "Mahesh",
            "aadhar": "29383989838930",
            "pan": "JJ928392JH",
            "pincode": 538494
        }
    }

    sender_id = "919876543210"

    resp = add_data(sender_id, json_data)
    resp = get_data(
        "testing_crud_api",
        sender_id,
        {"name": "Mahesh", "mobile_number": "919876543210"}
    )
    resp = get_crud_metadata("testing_crud_api", sender_id)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)

    event = {
        'source_code': source_code,
        'predefined_objects': {
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg'
        }
    }

    data = CallbackUtility.main_pyscript_handler(event, None)

    assert data['statusCode'] == 422
    assert "Missing bot id" in data['body']
    assert "Error on Line 16" in data['body']

def test_pyscript_handler_for_crud_metadata_without_collection_name_in_main_pyscript():
    source_code = '''
    json_data = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "data": {
            "mobile_number": "919876543210",
            "name": "Mahesh",
            "aadhar": "29383989838930",
            "pan": "JJ928392JH",
            "pincode": 538494
        }
    }

    sender_id = "919876543210"

    resp = add_data(sender_id, json_data)
    resp = get_data(
        "testing_crud_api",
        sender_id,
        {"name": "Mahesh", "mobile_number": "919876543210"}
    )
    resp = get_crud_metadata("", sender_id)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)

    event = {
        'source_code': source_code,
        'predefined_objects': {
            'bot': 'test_bot',
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {'bot': 'test_bot'},
            'intent': 'k_multimedia_msg'
        }
    }

    data = CallbackUtility.main_pyscript_handler(event, None)

    assert data['statusCode'] == 422
    assert "Missing collection name" in data['body']
    assert "Error on Line" in data['body']
    assert 'get_crud_metadata("", sender_id)' in data['body']

def test_pyscript_handler_for_get_data_in_main_pyscript():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api",
            # "is_secure": ["mobile_number"],
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
            }
        }

    sender_id = "919876543210"

    resp = add_data(sender_id,json_data)
    resp = get_data("testing_crud_api",sender_id,{"name":"Mahesh", "mobile_number":"919876543210"})
    # resp = delete_data("67aafc787f4e6043f050496e",sender_id)
    # resp = update_data("67aafc787f4e6043f050496e",sender_id,json_data)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {'bot': 'test_bot'},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.main_pyscript_handler(event, None)
    print(data)
    bot_response = data['body']['bot_response']
    print(bot_response)
    assert bot_response['data'][0]['collection_name'] == 'testing_crud_api'
    assert bot_response['data'][0]['is_secure'] == []
    assert bot_response['data'][0]['data'] == {'mobile_number': '919876543210', 'name': 'Mahesh'}
    assert data == {
        'statusCode': 200,
        'body': {
            'bot': 'test_bot',
            'sender_id': '919876543210',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {'bot': 'test_bot'},
            'intent': 'k_multimedia_msg',
            'bot_response': bot_response,
            'json_data': {'collection_name': 'testing_crud_api', 'is_secure': [],
                          'data': {'mobile_number': '919876543210', 'name': 'Mahesh'}},
            'resp': bot_response
        }
    }


def test_pyscript_handler_for_get_data_without_bot_in_main_pyscript():
    source_code = '''
    sender_id = "919876543210"

    resp = get_data(
        "testing_crud_api",
        sender_id,
        {"name": "Mahesh", "mobile_number": "919876543210"}
    )
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)

    event = {
        'source_code': source_code,
        'predefined_objects': {
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg'
        }
    }

    data = CallbackUtility.main_pyscript_handler(event, None)

    assert data['statusCode'] == 422
    assert "Missing bot id" in data['body']
    assert "Error on Line 4" in data['body']

def test_pyscript_handler_for_update_data_in_main_pyscript():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api",
            # "is_secure": ["mobile_number"],
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
            }
        }
    update_json_data = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "data": {
            "mobile_number": "919876543210",
            "name": "Mahesh SV",
        }
    }
    sender_id = "919876543210"

    resp = add_data(sender_id,json_data)
    collection_id=str(resp['data']['_id'])
    resp = update_data(collection_id, sender_id, update_json_data)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {'bot': 'test_bot'},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.main_pyscript_handler(event, None)
    bot_response = data['body']['bot_response']
    print(data)
    bot_response_id = (
        data['body']['bot_response']['data']['_id']
        if data.get('body', {}).get('bot_response', {}).get('data')
        else None
    )
    assert bot_response == {'message': 'Record updated!', 'data': {'_id': bot_response_id}}


def test_pyscript_handler_for_update_data_without_bot_in_main_pyscript():
    source_code = '''
    json_data = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "data": {
            "mobile_number": "919876543210",
            "name": "Mahesh",
        }
    }

    update_json_data = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "data": {
            "mobile_number": "919876543210",
            "name": "Mahesh SV",
        }
    }

    sender_id = "919876543210"

    resp = add_data(sender_id, json_data)
    collection_id = str(resp['data']['_id'])
    resp = update_data(collection_id, sender_id, update_json_data)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)

    event = {
        'source_code': source_code,
        'predefined_objects': {
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg'
        }
    }

    data = CallbackUtility.main_pyscript_handler(event, None)

    assert data['statusCode'] == 422
    assert "Missing bot id" in data['body']
    assert "Error on Line 22" in data['body']


def test_pyscript_handler_for_get_data_after_update_in_main_pyscript():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api",
            # "is_secure": ["mobile_number"],
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
            }
        }
    update_json_data = {
        "collection_name": "testing_crud_api",
        "is_secure": [],
        "data": {
            "mobile_number": "919876543210",
            "name": "Mahesh SV",
        }
    }
    sender_id = "919876543210"

    resp = add_data(sender_id,json_data)
    collection_id=str(resp['data']['_id'])
    update_resp = update_data(collection_id,sender_id,update_json_data)
    resp = get_data("testing_crud_api",sender_id,{"name":"Mahesh SV", "mobile_number":"919876543210"})

    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {'bot': 'test_bot'},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.main_pyscript_handler(event, None)
    print(data)
    bot_response = data['body']['bot_response']
    print(bot_response)
    assert bot_response['data'][0]['collection_name'] == 'testing_crud_api'
    assert bot_response['data'][0]['is_secure'] == []
    assert bot_response['data'][0]['data'] == {'mobile_number': '919876543210', 'name': 'Mahesh SV'}


def test_pyscript_handler_for_delete_data_in_main_pyscript():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api1",
            # "is_secure": ["mobile_number"],
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
            }
        }

    sender_id = "919876543210"

    resp = add_data(sender_id,json_data)
    collection_id=str(resp['data']['_id'])
    resp = delete_data(collection_id,sender_id) 
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {'bot': 'test_bot'},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.main_pyscript_handler(event, None)
    bot_response = data['body']['bot_response']
    collection_id = bot_response['data']['_id']
    print(bot_response)
    assert bot_response == {'message': f'Collection with ID {collection_id} has been successfully deleted.',
                            'data': {'_id': collection_id}}


def test_pyscript_handler_for_delete_data_without_bot_in_main_pyscript():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api1",
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
            }
        }

    sender_id = "919876543210"

    resp = add_data(sender_id, json_data)
    collection_id = str(resp['data']['_id'])
    resp = delete_data(collection_id, sender_id)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)

    event = {
        'source_code': source_code,
        'predefined_objects': {
            'sender_id': '917506075263',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {},
            'intent': 'k_multimedia_msg'
        }
    }

    data = CallbackUtility.main_pyscript_handler(event, None)

    assert data['statusCode'] == 422
    assert "Missing bot id" in data['body']
    assert "Error on Line 13" in data['body']


def test_pyscript_handler_for_get_data_after_delete_in_main_pyscript():
    source_code = '''
    json_data = {
            "collection_name": "testing_crud_api",
            # "is_secure": ["mobile_number"],
            "is_secure": [],
            "data": {
                "mobile_number": "919876543210",
                "name": "Mahesh",
            }
        }

    sender_id = "919876543210"

    # resp = add_data(sender_id,json_data)
    resp = get_data("testing_crud_api",sender_id,{"name":"Mahesh SV", "mobile_number":"919876543210"})
    # resp = delete_data("67aafc787f4e6043f050496e",sender_id)
    # resp = update_data("67aafc787f4e6043f050496e",sender_id,json_data)
    bot_response = resp
    '''
    source_code = textwrap.dedent(source_code)
    event = {'source_code': source_code,
             'predefined_objects':
                 {'bot': 'test_bot', 'sender_id': '917506075263',
                  'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
                  'slot': {'bot': 'test_bot'},
                  'intent': 'k_multimedia_msg'
                  }
             }
    data = CallbackUtility.main_pyscript_handler(event, None)
    print(data)
    bot_response = data['body']['bot_response']
    print(bot_response)
    assert bot_response == {'data': []}
    assert data == {
        'statusCode': 200,
        'body': {
            'bot': 'test_bot',
            'sender_id': '919876543210',
            'user_message': '/k_multimedia_msg{"latitude": "25.2435955", "longitude": "82.9430092"}',
            'slot': {'bot': 'test_bot'},
            'intent': 'k_multimedia_msg',
            'bot_response': bot_response,
            'json_data': {'collection_name': 'testing_crud_api', 'is_secure': [],
                          'data': {'mobile_number': '919876543210', 'name': 'Mahesh'}},
            'resp': bot_response
        }
    }


def test_save_as_pdf_success_returns_media_id():
    # Arrange
    text = "## Hello\nThis is a markdown"
    bot_id = "bot123"
    sender = "user@domain.com"
    media_id = str(uuid.uuid4())

    # Mock UserMedia.save_markdown_as_pdf to return (anything, media_id)
    with patch.object(UserMedia, "save_markdown_as_pdf", return_value=("ignored", media_id)) as mock_save:
        # Act
        result = CallbackScriptUtility.save_as_pdf(text=text, bot=bot_id, sender_id=sender)

        # Assert
        assert result == media_id
        mock_save.assert_called_once_with(
            bot=bot_id,
            sender_id=sender,
            text=text,
            filepath="report.pdf"
        )


def test_save_as_pdf_error_raises_wrapped_exception():

    text = "bad markdown"
    bot_id = "bot123"
    sender = "user@domain.com"
    inner_err = Exception("disk full")

    with patch.object(UserMedia, "save_markdown_as_pdf", side_effect=inner_err) as mock_save:

        with pytest.raises(Exception) as exc:
            CallbackScriptUtility.save_as_pdf(text=text, bot=bot_id, sender_id=sender)

        # it should wrap the message
        assert str(exc.value) == f"encryption failed-{inner_err}"
        mock_save.assert_called_once_with(
            bot=bot_id,
            sender_id=sender,
            text=text,
            filepath="report.pdf"
        )

def test_decrypt_request_missing_fields():

    with pytest.raises(Exception) as exc:
        CallbackScriptUtility.decrypt_request({}, "dummy_pem")
    assert "Missing required encrypted data fields" in str(exc.value)

def test_decrypt_request_success(monkeypatch):

    encrypted_data_b64    = "fake_data_b64"
    encrypted_aes_key_b64 = "fake_key_b64"
    iv_b64                = "fake_iv_b64"
    request_body = {
        "encrypted_flow_data": encrypted_data_b64,
        "encrypted_aes_key":    encrypted_aes_key_b64,
        "initial_vector":       iv_b64
    }

    def fake_b64decode(val):
        if val == encrypted_aes_key_b64:
            return b'\xAA' * 32
        if val == encrypted_data_b64:
            return b"CIPHER_TEXT" + b"T" * 16
        if val == iv_b64:
            return b"\xBB" * 16
        return b""
    monkeypatch.setattr("kairon.shared.pyscript.callback_pyscript_utils.base64.b64decode", fake_b64decode)

    fake_priv = MagicMock()
    fake_aes_key = b"\x01" * 16
    fake_priv.decrypt.return_value = fake_aes_key
    monkeypatch.setattr(
        "kairon.shared.pyscript.callback_pyscript_utils.load_pem_private_key",
        lambda pem_bytes, password: fake_priv
    )

    class FakeDecryptor:
        def update(self, data):   return b'{"hello":"world"}'
        def finalize(self):       return b''
    class FakeCipher:
        def __init__(self, algo, mode): pass
        def decryptor(self):        return FakeDecryptor()
    monkeypatch.setattr("kairon.shared.pyscript.callback_pyscript_utils.Cipher", FakeCipher)

    monkeypatch.setattr("kairon.shared.pyscript.callback_pyscript_utils.jsond.loads", lambda txt: {"hello":"world"})

    result = CallbackScriptUtility.decrypt_request(request_body, "any_pem_string")

    assert result["decryptedBody"]          == {"hello":"world"}
    assert result["aesKeyBuffer"]           == fake_aes_key
    assert result["initialVectorBuffer"]    == b"\xBB" * 16

def test_decrypt_request_rsa_failure(monkeypatch):
    request_body = {
        "encrypted_flow_data": "d1",
        "encrypted_aes_key":   "d2",
        "initial_vector":      "d3"
    }
    monkeypatch.setattr("kairon.shared.pyscript.callback_pyscript_utils.base64.b64decode", lambda x: b"\x00"*16)
    # Make load_pem_private_key().decrypt(...) throw
    fake_priv = MagicMock()
    fake_priv.decrypt.side_effect = Exception("RSA bad")
    monkeypatch.setattr(
        "kairon.shared.pyscript.callback_pyscript_utils.load_pem_private_key",
        lambda pem_bytes, password: fake_priv
    )

    with pytest.raises(Exception) as exc:
        CallbackScriptUtility.decrypt_request(request_body, "pem")
    assert "decryption failed-RSA bad" in str(exc.value)

def test_encrypt_response_invalid_args():

    with pytest.raises(Exception) as exc:
        CallbackScriptUtility.encrypt_response({"a":1}, None, b"iv0123456789abcd")
    assert "AES key cannot be None" in str(exc.value)

    with pytest.raises(Exception) as exc:
        CallbackScriptUtility.encrypt_response({"a":1}, b"\x00"*16, None)
    assert "Initialization vector (IV) cannot be None" in str(exc.value)

def test_encrypt_response_success(monkeypatch):
    response_body = {"foo":"bar"}
    aes_key_buffer = b"\x11" * 16
    iv_buffer      = b"\x22" * 12
    monkeypatch.setattr("kairon.shared.pyscript.callback_pyscript_utils.jsond.dumps", lambda obj: "dumped_json")

    class FakeEncryptor:
        def __init__(self): self.tag = b"TAGBYTES12345678"  # 16 bytes
        def update(self, data):    return b"ENC_BYTES"
        def finalize(self):        return b""
    class FakeCipher:
        def __init__(self, algo, mode): pass
        def encryptor(self):        return FakeEncryptor()
    monkeypatch.setattr("kairon.shared.pyscript.callback_pyscript_utils.Cipher", FakeCipher)
    monkeypatch.setattr("kairon.shared.pyscript.callback_pyscript_utils.base64.b64encode", lambda data: b"BASE64ENC")
    result = CallbackScriptUtility.encrypt_response(response_body, aes_key_buffer, iv_buffer)
    assert result == "BASE64ENC"

def test_save_data_success_returns_id():
    bot_id = "bot123"
    user = "aniket"
    payload = [{
        "collection_name": "orders",
        "data": {"a": 1},
        "source": "whatsapp",
        "received_at": datetime.utcnow(),
    }]
    fake_id = ObjectId()

    mock_insert_many_result = MagicMock()
    mock_insert_many_result.inserted_ids = [fake_id]

    mock_collection = MagicMock()
    mock_collection.insert_many.return_value = mock_insert_many_result

    with patch.object(
        AnalyticsCollectionData,
        "_get_collection",
        return_value=mock_collection
    ):
        result = CallbackScriptUtility.add_data_analytics(
            user=user,
            payload=payload,
            bot=bot_id
        )

        assert result["message"] == "Records saved!"

        mock_collection.insert_many.assert_called_once()

        docs = mock_collection.insert_many.call_args[0][0]
        assert len(docs) == 1

        doc = docs[0]
        assert doc["bot"] == bot_id
        assert doc["user"] == user
        assert doc["collection_name"] == "orders"
        assert doc["data"] == {"a": 1}
        assert doc["source"] == "whatsapp"
        assert doc["is_data_processed"] is False

def test_fetch_data_returns_correct_format():
    bot_id = "bot123"
    collection_name = "orders"

    fake_result = [{
        "_id": str(ObjectId()),
        "collection_name": collection_name,
        "source": "whatsapp",
        "received_at": datetime.utcnow(),
        "data": {"x": 1},
        "is_data_processed": False
    }]

    mock_cursor = MagicMock()
    mock_cursor.__iter__.return_value = fake_result

    with patch.object(
        AnalyticsCollectionData._get_collection(),
        "aggregate",
        return_value=mock_cursor
    ) as mock_agg:

        result = CallbackScriptUtility.get_data_analytics(collection_name, {}, bot_id)

        assert "data" in result
        assert len(result["data"]) == 1

        row = result["data"][0]

        assert row["collection_name"] == collection_name
        assert row["data"] == {"x": 1}
        assert row["source"] == "whatsapp"
        assert row["is_data_processed"] is False

        mock_agg.assert_called_once()

def test_fetch_data_with_filters():
    bot_id = "bot123"
    collection_name = "orders"
    data_filters = {"is_data_processed": True, "source": "whatsapp"}

    fake_result = [{
        "_id": str(ObjectId()),
        "collection_name": collection_name.lower(),
        "source": "whatsapp",
        "received_at": datetime.utcnow(),
        "data": {"y": 2},
        "is_data_processed": True
    }]

    mock_cursor = MagicMock()
    mock_cursor.__iter__.return_value = fake_result

    with patch.object(
        AnalyticsCollectionData._get_collection(),
        "aggregate",
        return_value=mock_cursor
    ) as mock_agg:

        result = CallbackScriptUtility.get_data_analytics(collection_name, data_filters, bot_id)

        # Check result correctness
        assert "data" in result
        assert len(result["data"]) == 1

        row = result["data"][0]
        assert row["data"] == {"y": 2}
        assert row["is_data_processed"] is True
        assert row["source"] == "whatsapp"

        # Verify match filter is passed correctly to aggregate()
        expected_match = {
            "bot": bot_id,
            "collection_name": collection_name.lower(),
            "is_data_processed": True,
            "source": "whatsapp"
        }

        mock_agg.assert_called_once()
        args, kwargs = mock_agg.call_args
        pipeline = args[0]

        assert pipeline[0] == {"$match": expected_match}


def test_get_data_analytics_rejects_tenant_filter_keys():
    with pytest.raises(AppException, match="not allowed"):
        CallbackScriptUtility.get_data_analytics("orders", {"bot": "other"}, "bot123")
    with pytest.raises(AppException, match="not allowed"):
        CallbackScriptUtility.get_data_analytics("orders", {"$where": "1"}, "bot123")


@patch.object(PyscriptSharedUtility, "fetch_collection_data", return_value=[])
def test_get_data_raw_query_keeps_tenant(mock_fetch):
    PyscriptSharedUtility.get_data(
        "Col", "user", {"raw_query": {"source": "whatsapp"}}, bot="real")

    query = mock_fetch.call_args[0][0]
    assert query["bot"] == "real"
    assert query["collection_name"] == "col"
    assert query["source"] == "whatsapp"


def test_get_data_raw_query_rejects_bot_override():
    with pytest.raises(AppException, match="not allowed"):
        PyscriptSharedUtility.get_data(
            "Col", "user", {"raw_query": {"bot": "other"}}, bot="real")


def test_get_data_analytics_rejects_nested_operator():
    with pytest.raises(AppException, match=r"Filter key '\$where' is not allowed"):
        CallbackScriptUtility.get_data_analytics("orders", {"amount": {"$where": "1"}}, "bot123")


def test_get_data_raw_query_rejects_nested_operator():
    with pytest.raises(AppException, match=r"Filter key '\$where' is not allowed"):
        PyscriptSharedUtility.get_data(
            "Col", "user", {"raw_query": {"name": {"$where": "1"}}}, bot="real")
    with pytest.raises(AppException, match=r"Filter key '\$expr' is not allowed"):
        PyscriptSharedUtility.get_data(
            "Col", "user", {"raw_query": {"status": [{"$expr": 1}]}}, bot="real")


@patch.object(PyscriptSharedUtility, "fetch_collection_data", return_value=[])
def test_get_data_rejects_operator_inside_elem_match(mock_fetch):
    with pytest.raises(AppException, match=r"Filter key '\$where' is not allowed"):
        PyscriptSharedUtility.get_data(
            "Col", "user", {"city": {"$where": "1"}}, bot="real")
    mock_fetch.assert_not_called()


@patch.object(PyscriptSharedUtility, "fetch_collection_data", return_value=[])
def test_get_data_allows_nested_value_without_operator(mock_fetch):
    PyscriptSharedUtility.get_data(
        "Col", "user", {"address": {"city": "pune"}}, bot="real")
    query = mock_fetch.call_args[0][0]
    assert query["bot"] == "real"
    assert query["filterable_attrs"]["$elemMatch"]["v"] == {"city": "pune"}


def test_add_data_analytics_invalid_payload_type():
    bot_id = "bot123"
    user = "aniket"

    payload = {"collection_name": "orders"}

    with pytest.raises(Exception) as exc:
        CallbackScriptUtility.add_data_analytics(
            user=user,
            payload=payload,
            bot=bot_id
        )

    assert str(exc.value) == "Payload must be a list of dicts"

@patch("kairon.shared.cognition.data_objects.AnalyticsCollectionData.objects")
def test_mark_as_processed_success(mock_objects):
    bot_id = "bot123"
    user = "aniket"
    collection_name = "orders"

    mock_objects.return_value.update.return_value = 2

    result = CallbackScriptUtility.mark_as_processed(
        user=user,
        collection_name=collection_name,
        bot=bot_id
    )

    mock_objects.return_value.update.assert_called_once_with(
        set__user=user,
        set__is_data_processed=True,
        multi=True
    )

    assert result == {"message": "Records updated!"}

def test_mark_as_processed_no_records_found():
    with patch.object(AnalyticsCollectionData, "objects") as mock_objects:
        mock_objects.return_value.update.return_value = 0

        with pytest.raises(AppException) as exc:
            CallbackScriptUtility.mark_as_processed(
                user="aniket",
                collection_name="orders",
                bot="test_bot"
            )

        assert str(exc.value) == "No records found for given bot and collection_name"
        AnalyticsCollectionData.objects(bot="bot123", collection_name="orders").delete()

def test_update_data_analytics_success():
    bot_id = "bot123"
    collection_id = "abcd1234"

    payload = {
        "collection_name": "orders",
        "data": {"a": 1, "b": 2},
        "received_at": datetime.utcnow(),
        "source": "whatsapp",
        "is_data_processed": True
    }

    # Fake object returned by MongoEngine get()
    mock_obj = MagicMock()
    mock_obj.data = {"existing": 10}

    mock_qs = MagicMock()
    mock_qs.get.return_value = mock_obj

    with patch("kairon.shared.cognition.data_objects.AnalyticsCollectionData.objects", return_value=mock_qs):
        result = CallbackScriptUtility.update_data_analytics(
            collection_id=collection_id,
            user="aniket",
            payload=payload,
            bot=bot_id
        )

        mock_qs.get.assert_called_once_with()

        # Ensure data merge happened
        assert mock_obj.data == {"existing": 10, "a": 1, "b": 2}

        # Ensure other attributes updated
        assert mock_obj.collection_name == "orders"
        assert mock_obj.user == "aniket"
        assert mock_obj.source == "whatsapp"
        assert mock_obj.is_data_processed is True

        mock_obj.save.assert_called_once()
        assert result["message"] == "Record updated!"
        assert result["data"]["_id"] == collection_id

def test_update_data_analytics_not_found():
    bot_id = "bot123"
    collection_id = "nope987"

    payload = {"collection_name": "orders", "data": {}}

    mock_qs = MagicMock()
    mock_qs.get.side_effect = DoesNotExist()

    with patch("kairon.shared.cognition.data_objects.AnalyticsCollectionData.objects", return_value=mock_qs):
        with pytest.raises(AppException) as exc:
            CallbackScriptUtility.update_data_analytics(
                collection_id,
                user="aniket",
                payload=payload,
                bot=bot_id
            )

        assert "not found" in str(exc.value)

def test_delete_data_analytics_success():
    bot_id = "bot123"
    collection_id = "abcd1234"

    mock_qs = MagicMock()
    mock_qs.delete.return_value = None

    with patch("kairon.shared.cognition.data_objects.AnalyticsCollectionData.objects", return_value=mock_qs):
        result = CallbackScriptUtility.delete_data_analytics(collection_id, bot_id)

        mock_qs.delete.assert_called_once()

        assert result["message"] == f"Analytics Collection with ID {collection_id} has been successfully deleted."
        assert result["data"]["_id"] == collection_id

def test_delete_data_analytics_not_found():
    bot_id = "bot123"
    collection_id = "unknown123"

    # Simulate DoesNotExist being raised
    mock_qs = MagicMock()
    mock_qs.delete.side_effect = DoesNotExist()

    with patch("kairon.shared.cognition.data_objects.AnalyticsCollectionData.objects", return_value=mock_qs):
        with pytest.raises(AppException) as exc:
            CallbackScriptUtility.delete_data_analytics(collection_id, bot_id)

        assert "does not exists" in str(exc.value)


def test_extract_data_success():
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "success": True,
        "data": {
            "full_text": "PDF full text",
            "extracted_data": "Parsed output"
        }
    }

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=mock_response) as mock_post, \
         patch.object(Utility, "environment", {
             "llm": {"url": "http://fake-llm"},
             "llama_parse": {"key": "test-key"}
         }):

        result = CallbackScriptUtility.extract_data(
            input_source="https://example.com/test.pdf",
            prompt="Summarize {document}",
            bot="bot123",
            user="test_user"
        )

        assert result["full_text"] == "PDF full text"
        assert result["extracted_data"] == "Parsed output"

        mock_post.assert_called_once()

def test_extract_data_no_prompt():
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "success": True,
        "data": {
            "full_text": "PDF text",
            "extracted_data": None
        }
    }

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=mock_response), \
         patch.object(Utility, "environment", {
             "llm": {"url": "http://fake-llm"},
             "llama_parse": {"key": "test-key"}
         }):

        result = CallbackScriptUtility.extract_data(
            input_source="https://example.com/test.pdf",
            prompt=None,
            bot="bot123",
            user="test_user"
        )

        assert result["full_text"] == "PDF text"
        assert result["extracted_data"] is None


def test_extract_data_api_failure_status():
    mock_response = MagicMock()
    mock_response.status_code = 500
    mock_response.text = "Internal Server Error"

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=mock_response), \
         patch.object(Utility, "environment", {
             "llm": {"url": "http://fake-llm"},
             "llama_parse": {"key": "test-key"}
         }):

        with pytest.raises(Exception) as exc:
            CallbackScriptUtility.extract_data(
                input_source="https://example.com/test.pdf",
                bot="bot123",
                user="test_user"
            )

        assert "Internal Server Error" in str(exc.value)


def test_extract_data_api_success_false():
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "success": False,
        "message": "Parsing failed"
    }

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=mock_response), \
         patch.object(Utility, "environment", {
             "llm": {"url": "http://fake-llm"},
             "llama_parse": {"key": "test-key"}
         }):

        with pytest.raises(Exception):
            CallbackScriptUtility.extract_data(
                input_source="https://example.com/test.pdf",
                bot="bot123",
                user="test_user"
            )


def test_extract_data_payload_structure():
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "success": True,
        "data": {
            "full_text": "PDF content",
            "extracted_data": "summary"
        }
    }

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=mock_response) as mock_post, \
         patch.object(Utility, "environment", {
             "llm": {"url": "http://fake-llm"},
             "llama_parse": {"key": "test-key"}
         }):

        CallbackScriptUtility.extract_data(
            input_source="https://example.com/test.pdf",
            prompt="Summarize",
            bot="bot123",
            user="test_user",
            high_res_ocr=True
        )

        args, kwargs = mock_post.call_args

        assert kwargs["json"]["input_source"] == "https://example.com/test.pdf"
        assert kwargs["json"]["parsing_instruction"] == "Summarize"
        assert kwargs["json"]["user"] == "test_user"
        assert kwargs["json"]["llama_parser_api_key"] == "test-key"
        assert kwargs["json"]["result_type"] == "markdown"
        assert kwargs["json"]["high_res_ocr"]
        assert kwargs["json"]["language"] == "en"
        assert kwargs["json"]["llm_type"] == "openrouter"


def test_process_instruction_embedding():
    mock_secret = MagicMock()
    mock_secret.api_key = "encrypted"

    mock_qs = MagicMock()
    mock_qs.first.return_value = mock_secret

    fake_response = MagicMock()
    fake_response.json.return_value = {"embedding": [1, 2, 3]}
    fake_response.raise_for_status = MagicMock()

    with patch("kairon.shared.admin.data_objects.LLMSecret.objects", return_value=mock_qs), \
         patch("kairon.shared.utils.Utility.decrypt_message", return_value="decrypted_key"), \
         patch("kairon.shared.pyscript.safe_httpx.request", return_value=fake_response), \
         patch("kairon.shared.utils.Utility.environment", {"llm": {"url": "http://fake-llm"}}):

        result = CallbackScriptUtility.process_instruction(
            data_list=["hello world"],
            prompt="",
            operation_type="embedding",
            model_id="text-embedding-3-small",
            bot="bot123",
            user="test_user"
        )

        assert "embeddings" in result
        assert result["embeddings"] == {"embedding": [1, 2, 3]}


def test_process_instruction_embedding_strips_platform_keys():
    mock_secret = MagicMock()
    mock_secret.api_key = "encrypted"
    mock_qs = MagicMock()
    mock_qs.first.return_value = mock_secret
    fake_response = MagicMock()
    fake_response.raise_for_status = MagicMock()
    fake_response.json.return_value = {
        "embedding": [1, 2, 3],
        "kwargs": {"api_key": "decrypted_key", "model": "text-embedding-3-small"},
        "echo": [{"llama_parser_api_key": "parse-key", "text": "kept"}],
    }

    with patch("kairon.shared.admin.data_objects.LLMSecret.objects", return_value=mock_qs), \
         patch("kairon.shared.utils.Utility.decrypt_message", return_value="decrypted_key"), \
         patch("kairon.shared.pyscript.safe_httpx.request", return_value=fake_response), \
         patch("kairon.shared.utils.Utility.environment", {"llm": {"url": "http://fake-llm"}}):
        result = CallbackScriptUtility.process_instruction(
            data_list=["hello world"],
            prompt="",
            operation_type="embedding",
            model_id="text-embedding-3-small",
            bot="bot123",
            user="test_user",
        )

    assert result["embeddings"]["kwargs"] == {"model": "text-embedding-3-small"}
    assert result["embeddings"]["echo"] == [{"text": "kept"}]
    assert "decrypted_key" not in str(result)
    assert "parse-key" not in str(result)


def test_extract_data_strips_platform_keys():
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "success": True,
        "data": {
            "full_text": "PDF full text",
            "extracted_data": {
                "llama_parser_api_key": "test-key",
                "api_key": "llm-key",
                "title": "kept",
            },
        },
    }

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=mock_response), \
         patch.object(Utility, "environment", {
             "llm": {"url": "http://fake-llm"},
             "llama_parse": {"key": "test-key"},
         }):
        result = CallbackScriptUtility.extract_data(
            input_source="https://example.com/test.pdf",
            bot="bot123",
            user="test_user",
        )

    assert result["full_text"] == "PDF full text"
    assert result["extracted_data"] == {"title": "kept"}
    assert "test-key" not in str(result)
    assert "llm-key" not in str(result)


def test_process_instruction_completion():
    from kairon.shared.admin.data_objects import LLMSecret

    mock_secret = MagicMock()
    mock_secret.api_key = "encrypted"

    mock_qs = MagicMock()
    mock_qs.first.return_value = mock_secret

    fake_response = MagicMock()
    fake_response.json.return_value = {"formatted_response": "summary result"}
    fake_response.raise_for_status = MagicMock()

    with patch("kairon.shared.admin.data_objects.LLMSecret.objects", return_value=mock_qs), \
            patch("kairon.shared.utils.Utility.decrypt_message", return_value="decrypted_key"), \
            patch("kairon.shared.pyscript.safe_httpx.request", return_value=fake_response), \
            patch("kairon.shared.utils.Utility.environment", {"llm": {"url": "http://fake-llm"}}):
        result = CallbackScriptUtility.process_instruction(
            data_list=["This is document"],
            prompt="Summarize {document}",
            operation_type="completion",
            model_id="openai/gpt-4o-mini",
            bot="bot123",
            user="test_user"
        )

        assert result == "summary result"


def test_process_instruction_completion_rejects_non_string_document():
    with patch("kairon.shared.pyscript.safe_httpx.request") as request:
        with pytest.raises(AppException, match="Prompt and document must be strings"):
            CallbackScriptUtility.process_instruction(
                data_list=[len],
                prompt="{document}",
                operation_type="completion",
                model_id="openai/gpt-4o-mini",
                bot="bot123",
                user="test_user",
            )
        request.assert_not_called()


def test_process_instruction_completion_does_not_walk_format_attributes():
    from kairon.shared.admin.data_objects import LLMSecret

    mock_secret = MagicMock()
    mock_secret.api_key = "encrypted"
    mock_qs = MagicMock()
    mock_qs.first.return_value = mock_secret
    fake_response = MagicMock()
    fake_response.json.return_value = {"formatted_response": "ok"}
    fake_response.raise_for_status = MagicMock()
    sent = {}

    def capture(method, url, json=None, **kwargs):
        sent["content"] = json["messages"][0]["content"]
        return fake_response

    prompt = "prefix {document.__globals__[Utility]} {document} tail"
    with patch("kairon.shared.admin.data_objects.LLMSecret.objects", return_value=mock_qs), \
            patch("kairon.shared.utils.Utility.decrypt_message", return_value="decrypted_key"), \
            patch("kairon.shared.pyscript.safe_httpx.request", side_effect=capture), \
            patch("kairon.shared.utils.Utility.environment", {"llm": {"url": "http://fake-llm"}}):
        result = CallbackScriptUtility.process_instruction(
            data_list=["{document}"],
            prompt=prompt,
            operation_type="completion",
            model_id="openai/gpt-4o-mini",
            bot="bot123",
            user="test_user",
        )

    assert result == "ok"
    assert sent["content"] == "prefix {document.__globals__[Utility]} {document} tail"
    assert "secret" not in sent["content"]


PROCESS_INSTRUCTION_PATH = "kairon.shared.pyscript.callback_pyscript_utils.CallbackScriptUtility.process_instruction"
FAKE_EMBEDDINGS = {"embeddings": [[0.1] * 3072]}


def test_create_vector_collection_success():
    mock_client = MagicMock()
    mock_client.get_collections.return_value.collections = []

    mock_schema = MagicMock()

    with patch("qdrant_client.QdrantClient", return_value=mock_client), \
         patch("kairon.shared.pyscript.callback_pyscript_utils.ActionUtility.get_bot_settings") as mock_get_bot_settings, \
         patch("kairon.shared.cognition.data_objects.CognitionSchema", return_value=mock_schema), \
         patch("kairon.shared.cognition.data_objects.SchemaMetadata"), \
         patch("kairon.shared.cognition.data_objects.ColumnMetadata", side_effect=lambda **x: x), \
         patch("kairon.shared.utils.Utility.environment", {"vector": {"db": "http://fake-qdrant"}}), \
         patch(PROCESS_INSTRUCTION_PATH, return_value=FAKE_EMBEDDINGS) as mock_proc:

        mock_get_bot_settings.return_value = {"llm_settings": {"enable_faq": True}}

        result = CallbackScriptUtility.create_vector_collection(
            collection_name="test_collection",
            model_id="text-embedding-3-small",
            user="test_user",
            metadata=[{"name": "column1"}],
            bot="bot123"
        )

        mock_proc.assert_called_once_with(
            ["This is a text to get embedding size"],
            "This is test prompt", "embedding", "text-embedding-3-small", "openrouter", "bot123", "admin"
        )
        mock_client.create_collection.assert_called_once()
        assert result["message"] == "collection created successfully"


def test_create_vector_collection_overwrite():
    mock_collection = MagicMock()
    mock_collection.name = "bot123_test_collection_faq_embd"

    mock_client = MagicMock()
    mock_client.get_collections.return_value.collections = [mock_collection]

    mock_existing_schema = MagicMock()
    mock_existing_schema.delete = MagicMock()

    mock_schema_cls = MagicMock()
    mock_schema_cls.objects.return_value.first.return_value = mock_existing_schema

    with patch("qdrant_client.QdrantClient", return_value=mock_client), \
         patch("kairon.shared.cognition.data_objects.CognitionSchema", mock_schema_cls), \
         patch("kairon.shared.pyscript.callback_pyscript_utils.ActionUtility.get_bot_settings") as mock_get_bot_settings, \
         patch("kairon.shared.cognition.data_objects.SchemaMetadata"), \
         patch("kairon.shared.cognition.data_objects.ColumnMetadata", side_effect=lambda **x: x), \
         patch("kairon.shared.utils.Utility.environment", {"vector": {"db": "http://fake-qdrant"}}), \
         patch(PROCESS_INSTRUCTION_PATH, return_value=FAKE_EMBEDDINGS):

        mock_get_bot_settings.return_value = {"llm_settings": {"enable_faq": True}}

        result = CallbackScriptUtility.create_vector_collection(
            collection_name="test_collection",
            model_id="text-embedding-3-large",
            user="test_user",
            metadata=[{"name": "column1"}],
            overwrite=True,
            bot="bot123"
        )

        mock_client.delete_collection.assert_called_once()
        mock_client.create_collection.assert_called_once()
        assert result["message"] == "collection created successfully"


def test_create_vector_collection_embedding_metadata_exists():
    mock_client = MagicMock()
    mock_client.get_collections.return_value.collections = []

    with patch("qdrant_client.QdrantClient", return_value=mock_client), \
            patch("kairon.shared.cognition.data_objects.CognitionSchema") as mock_schema_class, \
            patch("kairon.shared.pyscript.callback_pyscript_utils.ActionUtility.get_bot_settings") as mock_get_bot_settings, \
            patch("kairon.shared.cognition.data_objects.SchemaMetadata"), \
            patch("kairon.shared.cognition.data_objects.ColumnMetadata", side_effect=lambda **x: x), \
            patch("kairon.shared.utils.Utility.environment", {"vector": {"db": "http://fake-qdrant"}}), \
            patch(PROCESS_INSTRUCTION_PATH, return_value=FAKE_EMBEDDINGS):

        mock_get_bot_settings.return_value = {"llm_settings": {"enable_faq": True}}

        mock_schema_class.objects.return_value.first.return_value = None
        mock_instance = MagicMock()
        mock_schema_class.return_value = mock_instance

        result = CallbackScriptUtility.create_vector_collection(
            collection_name="test_collection",
            model_id="text-embedding-3-large",
            user="test_user",
            bot="bot123"
        )

        assert result["message"] == "collection created successfully"
        mock_client.create_collection.assert_called_once()
        assert mock_instance.save.called
        assert mock_instance.schema_metadata is not None


def test_create_vector_collection_exists():
    mock_collection = MagicMock()
    mock_collection.name = "bot123_test_collection_faq_embd"

    mock_client = MagicMock()
    mock_client.get_collections.return_value.collections = [mock_collection]

    with patch("qdrant_client.QdrantClient", return_value=mock_client), \
         patch("kairon.shared.pyscript.callback_pyscript_utils.ActionUtility.get_bot_settings") as mock_get_bot_settings, \
         patch("kairon.shared.utils.Utility.environment", {"vector": {"db": "http://fake-qdrant"}}), \
         patch(PROCESS_INSTRUCTION_PATH, return_value=FAKE_EMBEDDINGS):

        mock_get_bot_settings.return_value = {"llm_settings": {"enable_faq": True}}

        result = CallbackScriptUtility.create_vector_collection(
            collection_name="test_collection",
            model_id="text-embedding-3-large",
            user="test_user",
            bot="bot123"
        )

        assert result["message"] == "collection already exists"
        mock_client.create_collection.assert_not_called()


def test_create_vector_collection_llm_disabled():
    with patch("kairon.shared.pyscript.callback_pyscript_utils.ActionUtility.get_bot_settings") as mock_get_bot_settings, \
         patch("kairon.shared.utils.Utility.environment", {"vector": {"db": "http://fake-qdrant"}}):

        mock_get_bot_settings.return_value = {"llm_settings": {"enable_faq": False}}

        with pytest.raises(AppException) as exc:
            CallbackScriptUtility.create_vector_collection(
                collection_name="test_collection",
                model_id="text-embedding-3-large",
                user="test_user",
                bot="bot123"
            )

        assert "LLM is disabled, please enable it" in str(exc.value)


def test_analytics_worker_handles_app_exception(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))

    def mock_exec(*args, **kwargs):
        raise AppException("LLM is disabled, please enable it")

    def mock_cleanup(*args, **kwargs):
        return

    monkeypatch.setattr("builtins.exec", mock_exec)
    monkeypatch.setattr(analytics_worker, "_cleanup_and_exit", mock_cleanup)
    analytics_worker.main()
    captured = capsys.readouterr()

    assert '"success": false' in captured.out.lower()
    assert '"message": "LLM is disabled, please enable it"' in captured.out


def _run_analytics_worker(monkeypatch, capsys, source, safe_globals):
    payload = {
        "source_code": source,
        "safe_globals": safe_globals,
        "predefined_objects": {},
        "bot": "bot-lock",
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload) + "\n"))
    monkeypatch.setattr(analytics_worker, "_cleanup_and_exit", lambda code: None)
    analytics_worker.main()
    return capsys.readouterr().out


def test_analytics_worker_keeps_safe_python(monkeypatch, capsys):
    output = _run_analytics_worker(
        monkeypatch,
        capsys,
        "text = html.escape('<b>')\nvalue = len([1, 2, 3])",
        ["html"],
    )
    parsed = json.loads(output)
    assert parsed["success"] is True
    assert parsed["data"]["text"] == "&lt;b&gt;"
    assert parsed["data"]["value"] == 3
    assert "_print" not in parsed["data"]


def test_analytics_worker_blocks_import_open_and_private_attr(monkeypatch, capsys):
    output = _run_analytics_worker(monkeypatch, capsys, "import os", ["json"])
    assert '"success": false' in output.lower()
    assert "unauthorized" in output.lower()

    output = _run_analytics_worker(monkeypatch, capsys, "open('/etc/passwd')", ["json"])
    assert '"success": false' in output.lower()
    assert "open" in output.lower()

    output = _run_analytics_worker(monkeypatch, capsys, "x = ().__class__", ["json"])
    assert '"success": false' in output.lower()
    assert "invalid attribute" in output.lower()


def test_analytics_worker_rejects_bot_override(monkeypatch, capsys):
    """Bindings now live in the runner: the worker proxies the call, the runner refuses the override."""
    import socket
    import threading
    from kairon.shared.pyscript.script_bind import bind_script_args
    from kairon.shared.pyscript.script_rpc import serve

    parent, child = socket.socketpair()
    handlers = {"add_data": bind_script_args(lambda user, payload, bot=None: bot, bot="real-bot")}
    thread = threading.Thread(target=serve, args=(parent, handlers), daemon=True)
    thread.start()
    payload = {
        "source_code": "add_data('user', {}, bot='other-bot')",
        "safe_globals": ["add_data"], "rpc": ["add_data"], "rpc_fd": child.fileno(),
        "predefined_objects": {}, "bot": "real-bot",
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload) + "\n"))
    monkeypatch.setattr(analytics_worker, "_cleanup_and_exit", lambda code: None)
    analytics_worker.main()
    parsed = json.loads(capsys.readouterr().out)
    parent.close()
    assert parsed["success"] is False
    assert "cannot be overridden" in parsed["message"]


def test_script_http_rejects_cloud_targets():
    from kairon.shared.pyscript.script_http import script_httpx

    blocked = [
        "http://169.254.169.254/latest/meta-data/",
        "http://2852039166/latest/meta-data/",
        "http://0xa9fea9fe/latest/meta-data/",
        "https://s3.amazonaws.com/bucket",
        "https://bucket.s3.us-east-1.amazonaws.com/key",
        "s3://bucket/key",
        "http://metadata.google.internal/computeMetadata/v1/",
        "https://management.azure.com/",
        "file:///etc/passwd",
        "//169.254.169.254/latest/meta-data",
        "http://127.0.0.1/",
        "http://10.1.2.3/",
        "http://192.168.0.5/",
        "http://172.16.0.5/",
        "http://[::1]/",
        "http://[::ffff:10.1.2.3]/",
        "http://100.100.100.200/latest/meta-data/",
        "http://[fd20:ce::254]/",
        "http://[fd00:c1::a9fe:a9fe]/",
        "http://192.0.0.192/latest/attributes",
        "http://168.63.129.16/",
        "http://100.64.1.1/",
        "http://020000000/",
        "http://localhost/",
        "http://minio:9000/bucket/key",
        "http://minio.default.svc.cluster.local:9000/bucket/key",
        "http://s3.internal/bucket/key",
        "http://10.1.2.3:9000/bucket/key",
        "https://bucket.cos-internal.ap-guangzhou.tencentcos.cn/key",
        "https://bucket.cos.ap-guangzhou.myqcloud.com/key",
        "http://93.184.216.34/bucket/key?X-Amz-Algorithm=AWS4-HMAC-SHA256",
    ]
    for url in blocked:
        with pytest.raises(AppException, match="Cloud resource access is not allowed"):
            script_httpx.get(url)
    with pytest.raises(AppException, match="Cloud resource access is not allowed"):
        script_httpx.get("https://example.com", proxies={"https": "http://169.254.169.254:80"})


def test_script_http_rejects_internal_s3_signature_and_host(monkeypatch):
    import httpx2
    from kairon.shared.pyscript.script_http import script_httpx
    from kairon.shared.pyscript import safe_httpx

    def handle(self, request):
        raise AssertionError("storage request was sent")

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", handle)
    for kwargs in (
        {"headers": {"Host": "bucket.s3.amazonaws.com"}},
        {"headers": {"x-amz-content-sha256": "UNSIGNED-PAYLOAD"}},
        {"headers": {"Authorization": "AWS4-HMAC-SHA256 Credential=abc"}},
    ):
        with pytest.raises(AppException, match="Cloud resource access is not allowed"):
            script_httpx.get("http://93.184.216.34/x", **kwargs)
    with pytest.raises(AppException, match="Cloud resource access is not allowed"):
        safe_httpx.get(
            "http://127.0.0.1/bucket/key",
            headers={"x-amz-date": "20000101T000000Z"},
            _kairon_internal=safe_httpx.ALLOW_INTERNAL,
        )
    with pytest.raises(AppException, match="Cloud resource access is not allowed"):
        safe_httpx.get("http://minio:9000/bucket/key", _kairon_internal=safe_httpx.ALLOW_INTERNAL)


def test_guard_prepared_action_url_blocks_cloud_and_host_swap(monkeypatch):
    from kairon.shared.pyscript.script_http import guard_prepared_action_url

    def public(host, port):
        return [(2, 1, 6, "", ("93.184.216.34", 0))]

    monkeypatch.setattr("kairon.shared.pyscript.script_http.socket.getaddrinfo", public)

    with pytest.raises(AppException, match="Cloud resource access is not allowed"):
        guard_prepared_action_url("https://s3.amazonaws.com/b", "https://s3.amazonaws.com/b")
    with pytest.raises(AppException, match="Cloud resource access is not allowed"):
        guard_prepared_action_url(
            "https://$slot@example.com/x",
            "https://user:a@169.254.169.254/latest/meta-data",
        )
    with pytest.raises(AppException, match="HTTP action host cannot be changed"):
        guard_prepared_action_url("https://example.com/x", "https://evil.example/x")
    with pytest.raises(AppException, match="HTTP action host cannot be changed"):
        guard_prepared_action_url("https://$slot@example.com/x", "https://attacker@example.com/x")
    guard_prepared_action_url("https://example.com/$id", "https://example.com/42")


def test_script_http_rejects_link_local_resolution(monkeypatch):
    from kairon.shared.pyscript.script_http import script_httpx

    def fake_getaddrinfo(host, port):
        return [(2, 1, 6, "", ("169.254.169.254", 0))]

    monkeypatch.setattr("kairon.shared.pyscript.script_http.socket.getaddrinfo", fake_getaddrinfo)
    with pytest.raises(AppException, match="Cloud resource access is not allowed"):
        script_httpx.get("http://evil.example/latest/meta-data/")


def test_safe_httpx_blocks_redirect_hop_to_cloud(monkeypatch):
    import httpx2
    from kairon.shared.pyscript import safe_httpx

    def public(host, port):
        return [(2, 1, 6, "", ("93.184.216.34", 0))]

    monkeypatch.setattr("kairon.shared.pyscript.script_http.socket.getaddrinfo", public)

    def handle(self, request):
        return httpx2.Response(
            302,
            headers={"Location": "http://169.254.169.254/latest/meta-data"},
            request=request,
        )

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", handle)
    with pytest.raises(AppException, match="Cloud resource access is not allowed"):
        safe_httpx.get("http://example.com/start")


def test_safe_httpx_follows_same_host_redirect(monkeypatch):
    import httpx2
    from kairon.shared.pyscript import safe_httpx

    def public(host, port):
        return [(2, 1, 6, "", ("93.184.216.34", 0))]

    monkeypatch.setattr("kairon.shared.pyscript.script_http.socket.getaddrinfo", public)

    def handle(self, request):
        if str(request.url).endswith("/start"):
            return httpx2.Response(302, headers={"Location": "/done"}, request=request)
        return httpx2.Response(204, request=request)

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", handle)
    response = safe_httpx.get("http://example.com/start")
    assert response.status_code == 204


def test_script_blocks_documentation_range_and_ambiguous_host():
    from kairon.shared.pyscript.script_http import reject_cloud_url

    # safehttpx does not treat the documentation ranges as public.
    for url in ("http://203.0.113.5/ok", "http://[::ffff:203.0.113.5]/ok", "http://020000000/"):
        with pytest.raises(AppException, match="Cloud resource access is not allowed"):
            reject_cloud_url(url)


def test_script_flag_cannot_open_internal(monkeypatch):
    import httpx2
    from kairon.shared.pyscript.script_http import script_httpx

    def handle(self, request):
        raise AssertionError("internal request was sent")

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", handle)
    for kwargs in ({"allow_internal": True}, {"_kairon_internal": True}):
        with pytest.raises(AppException, match="Cloud resource access is not allowed"):
            script_httpx.get("http://127.0.0.1/", **kwargs)
        with pytest.raises(AppException, match="Cloud resource access is not allowed"):
            script_httpx.get("http://10.1.2.3/", **kwargs)


def test_host_sentinel_allows_loopback_not_metadata_or_s3(monkeypatch):
    import httpx2
    from kairon.shared.pyscript import safe_httpx

    def handle(self, request):
        return httpx2.Response(204, request=request)

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", handle)
    response = safe_httpx.get("http://127.0.0.1/health", _kairon_internal=safe_httpx.ALLOW_INTERNAL)
    assert response.status_code == 204
    blocked = [
        "http://169.254.169.254/latest/meta-data",
        "http://100.100.100.200/latest/meta-data/",
        "http://168.63.129.16/",
        "http://192.0.0.192/latest/attributes",
        "http://[fd20:ce::254]/",
        "https://s3.amazonaws.com/bucket",
        "https://bucket.s3.amazonaws.com/key",
        "s3://bucket/key",
        "http://minio:9000/bucket/key",
        "http://s3.internal/bucket/key",
        "https://bucket.oss-cn-hangzhou-internal.aliyuncs.com/key",
        "http://93.184.216.34/bucket/key?X-Amz-Algorithm=AWS4-HMAC-SHA256",
    ]
    for url in blocked:
        with pytest.raises(AppException, match="Cloud resource access is not allowed"):
            safe_httpx.get(url, _kairon_internal=safe_httpx.ALLOW_INTERNAL)
    with pytest.raises(AppException, match="Cloud resource access is not allowed"):
        safe_httpx.get("http://127.0.0.1/health", allow_internal=True)


def test_safe_httpx_pins_checked_address_and_fails_closed(monkeypatch):
    import socket
    import httpx2
    from kairon.shared.pyscript import safe_httpx
    from kairon.shared.pyscript.script_http import reject_cloud_url

    def public(host, port):
        if host == "mixed.example":
            return [
                (2, 1, 6, "", ("93.184.216.34", 0)),
                (2, 1, 6, "", ("10.0.0.1", 0)),
            ]
        if host == "missing.example":
            raise socket.gaierror("no such host")
        return [(2, 1, 6, "", ("93.184.216.34", 0))]

    monkeypatch.setattr("kairon.shared.pyscript.script_http.socket.getaddrinfo", public)
    seen = []

    def handle(self, request):
        seen.append((request.url.host, request.headers.get("host"), request.extensions.get("sni_hostname")))
        return httpx2.Response(204, request=request)

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", handle)
    response = safe_httpx.get("http://docs.example/x")
    # SecureTransport sets sni_hostname for every scheme.
    assert seen == [("93.184.216.34", "docs.example", "docs.example")]
    assert response.url.host == "docs.example"
    seen.clear()
    response = safe_httpx.get("https://docs.example/x")
    assert seen == [("93.184.216.34", "docs.example", "docs.example")]
    assert response.url.host == "docs.example"
    with pytest.raises(AppException, match="Cloud resource access is not allowed"):
        safe_httpx.get("http://mixed.example/x")
    with pytest.raises(AppException, match="Cloud resource access is not allowed"):
        reject_cloud_url("http://missing.example/")
    assert seen == [("93.184.216.34", "docs.example", "docs.example")]


def test_analytics_worker_blocks_cloud_http(monkeypatch, capsys):
    output = _run_analytics_worker(
        monkeypatch,
        capsys,
        "httpx.get('http://169.254.169.254/latest/meta-data/')",
        ["httpx"],
    )
    parsed = json.loads(output)
    assert parsed["success"] is False
    assert "Cloud resource access is not allowed" in parsed["message"]

    output = _run_analytics_worker(
        monkeypatch,
        capsys,
        "import requests\nrequests.get('https://storage.googleapis.com/bucket')",
        ["json"],
    )
    parsed = json.loads(output)
    assert parsed["success"] is False
    assert "Cloud resource access is not allowed" in parsed["message"]

    output = _run_analytics_worker(
        monkeypatch,
        capsys,
        "import httpx\nhttpx.get('https://storage.googleapis.com/bucket')",
        ["json"],
    )
    parsed = json.loads(output)
    assert parsed["success"] is False
    assert "Cloud resource access is not allowed" in parsed["message"]

    output = _run_analytics_worker(monkeypatch, capsys, "import googlemaps", ["json"])
    parsed = json.loads(output)
    assert parsed["success"] is False
    assert "Cloud resource access is not allowed" in parsed["message"]

    output = _run_analytics_worker(monkeypatch, capsys, "import boto3", ["json"])
    parsed = json.loads(output)
    assert parsed["success"] is False
    assert "Cloud resource access is not allowed" in parsed["message"]


def test_analytics_worker_allows_non_cloud_http(monkeypatch, capsys):
    class FakeResponse:
        status_code = 204
        text = "ok"

    monkeypatch.setattr(
        "kairon.shared.pyscript.safe_httpx.request",
        lambda method, url, **kwargs: FakeResponse(),
    )
    output = _run_analytics_worker(
        monkeypatch,
        capsys,
        "import httpx\nstatus = httpx.get('https://example.com').status_code",
        ["json"],
    )
    parsed = json.loads(output)
    assert parsed["success"] is True
    assert parsed["data"]["status"] == 204


_MODULE_ESCAPE_SCRIPT = textwrap.dedent("""
    import json
    import datetime
    import decimal
    import orjson
    import bs4
    from json import loads
    from httpx import get as req_get
    loads_ok = loads('{"a": 1}')["a"] == 1
    date_ok = datetime.datetime(2020, 1, 2).day == 2
    decimal_ok = decimal.Decimal("2") + decimal.Decimal("2") == decimal.Decimal("4")
    orjson_ok = orjson.loads(b'{"a": 1}')["a"] == 1
    soup_ok = bs4.BeautifulSoup("<p>hi</p>", "html.parser").p.get_text() == "hi"
    math_ok = math.sin(0) == 0
    digits_ok = string.digits == "0123456789"
    os_escaped = False
    try:
        candidate = json.codecs.sys.modules.get("os")
        os_escaped = candidate is not None
    except Exception:
        os_escaped = False
    from_import_escaped = False
    try:
        from datetime import sys as leaked_sys
        from_import_escaped = leaked_sys.modules.get("os") is not None
    except Exception:
        from_import_escaped = False
    getattr_escaped = False
    try:
        leaked = getattr(datetime, "sys")
        getattr_escaped = leaked is not None and leaked.modules.get("os") is not None
    except Exception:
        getattr_escaped = False
    builder_escaped = False
    try:
        from bs4 import builder as leaked_builder
        builder_escaped = leaked_builder.sys.modules.get("os") is not None
    except Exception:
        builder_escaped = False
    dotted_blocked = False
    try:
        import json.decoder
    except Exception as exc:
        dotted_blocked = "unauthorized" in str(exc).lower()
    import_os_blocked = False
    try:
        import os
    except Exception as exc:
        import_os_blocked = "unauthorized" in str(exc).lower()
    cloud_import_blocked = False
    try:
        import boto3
    except Exception as exc:
        cloud_import_blocked = "Cloud resource access is not allowed" in str(exc)
    cloud_http = False
    try:
        req_get("http://169.254.169.254/")
    except Exception as exc:
        cloud_http = "Cloud resource access is not allowed" in str(exc)
""")


def _exec_restricted(source, bind_real_json=True):
    from AccessControl.ZopeGuards import get_safe_globals
    from RestrictedPython import compile_restricted
    from kairon.shared.pyscript.script_http import install_script_import_guard

    script_globals = get_safe_globals()
    if bind_real_json:
        script_globals["json"] = json
    install_script_import_guard(script_globals)
    local_vars = {}
    exec(compile_restricted(source, "<inline code>", "exec"), script_globals, local_vars)
    return local_vars


def test_restricted_modules_cannot_reach_os():
    local_vars = _exec_restricted(_MODULE_ESCAPE_SCRIPT)
    assert local_vars["loads_ok"] is True
    assert local_vars["date_ok"] is True
    assert local_vars["decimal_ok"] is True
    assert local_vars["orjson_ok"] is True
    assert local_vars["soup_ok"] is True
    assert local_vars["math_ok"] is True
    assert local_vars["digits_ok"] is True
    assert local_vars["os_escaped"] is False
    assert local_vars["from_import_escaped"] is False
    assert local_vars["getattr_escaped"] is False
    assert local_vars["builder_escaped"] is False
    assert local_vars["dotted_blocked"] is True
    assert local_vars["import_os_blocked"] is True
    assert local_vars["cloud_import_blocked"] is True
    assert local_vars["cloud_http"] is True


def test_runner_blocks_module_escape():
    from kairon.shared.concurrency.actors.pyscript_runner import PyScriptRunner

    result = PyScriptRunner().execute(_MODULE_ESCAPE_SCRIPT, {}, timeout=30)
    assert result["os_escaped"] is False
    assert result["from_import_escaped"] is False
    assert result["getattr_escaped"] is False
    assert result["builder_escaped"] is False
    assert result["loads_ok"] is True
    assert result["soup_ok"] is True
    assert result["import_os_blocked"] is True
    assert result["cloud_http"] is True


def test_analytics_worker_blocks_module_escape(monkeypatch, capsys):
    output = _run_analytics_worker(monkeypatch, capsys, _MODULE_ESCAPE_SCRIPT, ["json", "bs4", "html"])
    parsed = json.loads(output)
    assert parsed["success"] is True
    assert parsed["data"]["os_escaped"] is False
    assert parsed["data"]["from_import_escaped"] is False
    assert parsed["data"]["getattr_escaped"] is False
    assert parsed["data"]["builder_escaped"] is False
    assert parsed["data"]["loads_ok"] is True
    assert parsed["data"]["soup_ok"] is True
    assert parsed["data"]["import_os_blocked"] is True


def test_runner_blocks_cloud_http():
    from kairon.shared.concurrency.actors.pyscript_runner import PyScriptRunner

    runner = PyScriptRunner()
    with pytest.raises(AppException, match="Cloud resource access is not allowed"):
        runner.execute("httpx.get('http://169.254.169.254/')", {}, timeout=30)
    with pytest.raises(AppException, match="unauthorized"):
        runner.execute("import os", {}, timeout=30)
    with pytest.raises(AppException, match="Cloud resource access is not allowed"):
        runner.execute("import googlemaps", {}, timeout=30)


def test_create_vector_collection_embedding_size_from_process_instruction():
    mock_client = MagicMock()
    mock_client.get_collections.return_value.collections = []

    embeddings_2048 = {"embeddings": [[0.1] * 2048]}

    with patch("qdrant_client.QdrantClient", return_value=mock_client), \
         patch("kairon.shared.pyscript.callback_pyscript_utils.ActionUtility.get_bot_settings") as mock_get_bot_settings, \
         patch("kairon.shared.cognition.data_objects.CognitionSchema") as mock_schema_class, \
         patch("kairon.shared.cognition.data_objects.SchemaMetadata") as mock_schema_meta, \
         patch("kairon.shared.cognition.data_objects.ColumnMetadata", side_effect=lambda **x: x), \
         patch("kairon.shared.utils.Utility.environment", {"vector": {"db": "http://fake-qdrant"}}), \
         patch(PROCESS_INSTRUCTION_PATH, return_value=embeddings_2048):

        mock_get_bot_settings.return_value = {"llm_settings": {"enable_faq": True}}
        mock_instance = MagicMock()
        mock_schema_class.return_value = mock_instance

        CallbackScriptUtility.create_vector_collection(
            collection_name="test_collection",
            model_id="qwen/qwen3-embedding-4b",
            user="test_user",
            bot="bot123"
        )

        create_call = mock_client.create_collection.call_args
        vector_params = create_call.kwargs.get("vectors_config") or create_call.args[0] if create_call.args else create_call.kwargs["vectors_config"]
        assert vector_params.size == 2048

        schema_meta_call = mock_schema_meta.call_args
        assert schema_meta_call.kwargs.get("size") == 2048
        assert schema_meta_call.kwargs.get("model_id") == "qwen/qwen3-embedding-4b"

MOCK_BOT = "test_bot_id"
MOCK_TOKEN = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.test_token"
MOCK_FLOW_NAME = "test_flow"
MOCK_SENDER_ID = "user_123"

MOCK_SUCCESS_RESPONSE = {
    "success": True,
    "message": "Rule executed successfully!",
    "data": {
        "responses": [{"text": "action executed "}],
        "errors": []
    },
    "error_code": 0
}

@patch("kairon.shared.pyscript.callback_pyscript_utils.Utility.http_request")
def test_invoke_agentic_flow_success(mock_http_request):

    mock_http_request.return_value = json.dumps({
        "success": True,
        "message": "Rule executed successfully!",
        "data": {
            "responses": [{"text": "action executed "}],
            "errors": []
        },
        "error_code": 0
    })

    result = CallbackScriptUtility.invoke_agentic_flow(
        flow_name=MOCK_FLOW_NAME,
        token=MOCK_TOKEN,
        slot_vals={"order_id": "123"},
        bot=MOCK_BOT,
        sender_id=MOCK_SENDER_ID
    )

    assert result["success"] is True
    assert result["data"]["responses"] == [{"text": "action executed "}]
    assert result["data"]["errors"] == []

    call_args, call_kwargs = mock_http_request.call_args

    assert call_args[0] == "post"
    assert f"/api/bot/{MOCK_BOT}/exec/flow" in call_args[1]

    assert call_args[2] == MOCK_TOKEN

    assert call_args[3] == MOCK_SENDER_ID

    assert call_kwargs["json_dict"] == {
        "name": MOCK_FLOW_NAME,
        "slot_vals": {"order_id": "123"},
        "sender_id": MOCK_SENDER_ID
    }

@patch("kairon.shared.pyscript.callback_pyscript_utils.Utility.http_request")
def test_invoke_agentic_flow_raises_on_empty_flow_name(mock_http_request):

    with pytest.raises(
        AppException,
        match="Agentic flow name is required"
    ):
        CallbackScriptUtility.invoke_agentic_flow(
            flow_name="",
            token=MOCK_TOKEN,
            bot=MOCK_BOT
        )

    mock_http_request.assert_not_called()

@patch("kairon.shared.pyscript.callback_pyscript_utils.Utility.http_request")
def test_invoke_agentic_flow_raises_on_none_flow_name(mock_http_request):

    with pytest.raises(
        AppException,
        match="Agentic flow name is required"
    ):
        CallbackScriptUtility.invoke_agentic_flow(
            flow_name=None,
            token=MOCK_TOKEN,
            bot=MOCK_BOT
        )

    mock_http_request.assert_not_called()

@patch("kairon.shared.pyscript.callback_pyscript_utils.Utility.http_request")
def test_invoke_agentic_flow_slot_vals_none_sends_empty_dict(mock_http_request):

    mock_http_request.return_value = json.dumps({
        "success": True,
        "data": {
            "responses": [],
            "errors": []
        },
        "error_code": 0
    })

    CallbackScriptUtility.invoke_agentic_flow(
        flow_name=MOCK_FLOW_NAME,
        token=MOCK_TOKEN,
        slot_vals=None,
        bot=MOCK_BOT,
        sender_id=MOCK_SENDER_ID
    )

    _, call_kwargs = mock_http_request.call_args

    assert call_kwargs["json_dict"]["slot_vals"] == {}


@patch("kairon.shared.pyscript.callback_pyscript_utils.Utility.http_request")
def test_invoke_agentic_flow_returns_parsed_dict(mock_http_request):

    mock_http_request.return_value = json.dumps({
        "success": True,
        "error_code": 0,
        "data": {
            "responses": [],
            "errors": []
        }
    })

    result = CallbackScriptUtility.invoke_agentic_flow(
        flow_name=MOCK_FLOW_NAME,
        token=MOCK_TOKEN,
        bot=MOCK_BOT
    )

    assert isinstance(result, dict)
    assert result["success"] is True

@patch("kairon.shared.pyscript.callback_pyscript_utils.Utility.http_request")
def test_invoke_agentic_flow_http_error(mock_http_request):

    mock_http_request.side_effect = Exception("Connection failed")

    with pytest.raises(Exception, match="Connection failed"):
        CallbackScriptUtility.invoke_agentic_flow(
            flow_name=MOCK_FLOW_NAME,
            token=MOCK_TOKEN,
            bot=MOCK_BOT
        )

LLM_ENV = {
    "llm": {
        "url": "http://fake-llm",
        "request_timeout": 45
    }
}

@pytest.fixture
def llm_enabled():
    with patch("kairon.shared.pyscript.callback_pyscript_utils.ActionUtility.get_bot_settings",
               return_value={"llm_settings": {"enable_faq": True}}):
        yield


@pytest.mark.usefixtures("llm_enabled")
def test_get_decision_success():
    body = {
        "decision_request": {"question": "approve?"},
        "user": "test_user",
        "invocation": {}
    }

    response = MagicMock()
    response.json.return_value = {"decision": "approve"}

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response), \
         patch("kairon.shared.utils.Utility.environment", LLM_ENV):

        result = CallbackScriptUtility.get_decision(
            "openrouter", body, "bot123"
        )

    assert result == {"decision": "approve"}
    response.raise_for_status.assert_called_once()


@pytest.mark.usefixtures("llm_enabled")
def test_get_decision_http_failure():
    body = {
        "decision_request": {"question": "approve?"},
        "user": "test_user",
        "invocation": {}
    }

    response = MagicMock()
    response.raise_for_status.side_effect = requests.HTTPError("500 Server Error")

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response), \
         patch("kairon.shared.utils.Utility.environment", LLM_ENV):

        with pytest.raises(requests.HTTPError):
            CallbackScriptUtility.get_decision(
                 "openrouter", body, "bot123"
            )

    response.json.assert_not_called()


@pytest.mark.usefixtures("llm_enabled")
def test_get_decision_missing_decision_request():
    body = {
        "user": "test_user",
        "invocation": {}
    }

    response = MagicMock()
    response.json.return_value = {"decision": "approve"}

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response) as mock_post, \
         patch("kairon.shared.utils.Utility.environment", LLM_ENV):

        CallbackScriptUtility.get_decision(
             "openrouter", body, "bot123"
        )

    assert mock_post.call_args.kwargs["json"]["decision_request"] is None

@pytest.mark.usefixtures("llm_enabled")
def test_get_decision_missing_user_and_invocation():
    body = {
        "decision_request": {"question": "approve?"}
    }

    response = MagicMock()
    response.json.return_value = {"decision": "approve"}

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response) as mock_post, \
         patch("kairon.shared.utils.Utility.environment", LLM_ENV):

        CallbackScriptUtility.get_decision(
            "openrouter", body, "bot123"
        )

    assert mock_post.call_args.kwargs["json"] == {
        "decision_request": {"question": "approve?"},
        "user": None,
        "invocation": {}
    }


class TestSetStoreBranchStatus:
    BOT = "branch_status_bot"
    OTHER_BOT = "branch_status_other_bot"

    def setup_method(self):
        from kairon.shared.data.data_objects import StorePageMetadata
        StorePageMetadata.objects(bot__in=[self.BOT, self.OTHER_BOT]).delete()

    def teardown_method(self):
        from kairon.shared.data.data_objects import StorePageMetadata
        StorePageMetadata.objects(bot__in=[self.BOT, self.OTHER_BOT]).delete()

    @staticmethod
    def _save(bot, config):
        from kairon.shared.data.data_objects import StorePageMetadata
        StorePageMetadata(bot=bot, user="u", config=config).save()

    @staticmethod
    def _get(bot):
        from kairon.shared.data.data_objects import StorePageMetadata
        return StorePageMetadata.objects(bot=bot).get()

    def test_updates_only_matching_branch_status(self):
        self._save(self.BOT, {"currency": "INR", "branches": [
            {"id": "b1", "name": "A", "status": True},
            {"id": "b2", "name": "B", "status": True}]})

        result = CallbackScriptUtility.set_store_branch_status("b1", False, bot=self.BOT)

        assert result == "Status updated for branch b1"
        cfg = self._get(self.BOT).config
        assert cfg["branches"] == [{"id": "b1", "name": "A", "status": False},
                                   {"id": "b2", "name": "B", "status": True}]
        assert cfg["currency"] == "INR"

    def test_enable_branch(self):
        self._save(self.BOT, {"branches": [{"id": "b1", "status": False}]})
        CallbackScriptUtility.set_store_branch_status("b1", True, bot=self.BOT)
        assert self._get(self.BOT).config["branches"][0]["status"] is True

    def test_updates_timestamp(self):
        self._save(self.BOT, {"branches": [{"id": "b1", "status": True}]})
        before = self._get(self.BOT).timestamp
        CallbackScriptUtility.set_store_branch_status("b1", False, bot=self.BOT)
        assert self._get(self.BOT).timestamp >= before

    def test_other_bot_untouched(self):
        self._save(self.BOT, {"branches": [{"id": "b1", "status": True}]})
        self._save(self.OTHER_BOT, {"branches": [{"id": "b1", "status": True}]})

        CallbackScriptUtility.set_store_branch_status("b1", False, bot=self.BOT)

        assert self._get(self.BOT).config["branches"][0]["status"] is False
        assert self._get(self.OTHER_BOT).config["branches"][0]["status"] is True

    def test_branch_not_found(self):
        self._save(self.BOT, {"branches": [{"id": "b1", "status": True}]})
        with pytest.raises(AppException, match="Branch 'zzz' not found"):
            CallbackScriptUtility.set_store_branch_status("zzz", False, bot=self.BOT)
        assert self._get(self.BOT).config["branches"][0]["status"] is True

    def test_no_branches_key(self):
        self._save(self.BOT, {"currency": "INR"})
        with pytest.raises(AppException, match="not found in store page metadata"):
            CallbackScriptUtility.set_store_branch_status("b1", False, bot=self.BOT)

    def test_metadata_not_found(self):
        with pytest.raises(AppException, match="Store page metadata not found"):
            CallbackScriptUtility.set_store_branch_status("b1", False, bot=self.BOT)

    def test_missing_bot(self):
        with pytest.raises(AppException, match="Missing bot id"):
            CallbackScriptUtility.set_store_branch_status("b1", True)

    @pytest.mark.parametrize("branch_id", [None, "", "   "])
    def test_invalid_branch_id(self, branch_id):
        with pytest.raises(AppException, match="branch_id is required"):
            CallbackScriptUtility.set_store_branch_status(branch_id, True, bot=self.BOT)

    @pytest.mark.parametrize("status", ["True", 1, 0, None])
    def test_invalid_status(self, status):
        self._save(self.BOT, {"branches": [{"id": "b1", "status": True}]})
        with pytest.raises(AppException, match="status must be a boolean"):
            CallbackScriptUtility.set_store_branch_status("b1", status, bot=self.BOT)
        assert self._get(self.BOT).config["branches"][0]["status"] is True

    def test_registered_in_callback_and_bound_to_bot(self):
        self._save(self.BOT, {"branches": [{"id": "b1", "status": True}]})
        with patch("kairon.async_callback.utils.ActorOrchestrator.run", return_value={}) as run:
            CallbackUtility.execute_script("x = 1", {"bot": self.BOT})

        fn = run.call_args.kwargs["predefined_objects"]["set_store_branch_status"]
        assert fn("b1", False) == "Status updated for branch b1"
        assert self._get(self.BOT).config["branches"][0]["status"] is False


AUDIO_B64 = "T2dnUwACAAAAAAAAAA=="


def _transcription_body(**extra):
    request = {"model": "openai/whisper-large-v3",
               "input_audio": {"data": AUDIO_B64, "format": "ogg"}}
    request.update(extra)
    return {"transcription_request": request, "user": "test_user", "invocation": {"flow": "voice"}}


@pytest.mark.usefixtures("llm_enabled")
def test_get_transcription_success():
    body = _transcription_body(language="en", response_format="json")
    response = MagicMock()
    response.json.return_value = {"text": "hello", "request_id": "rid"}

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response) as mock_post, \
            patch("kairon.shared.utils.Utility.environment", LLM_ENV), \
            patch("kairon.shared.pyscript.callback_pyscript_utils.get_request_id", return_value=None):
        result = CallbackScriptUtility.get_transcription("openrouter", body, "bot123")

    assert result == {"text": "hello", "request_id": "rid"}
    response.raise_for_status.assert_called_once()
    kwargs = mock_post.call_args.kwargs
    assert kwargs["url"] == "http://fake-llm/bot123/transcription/openrouter"
    assert kwargs["timeout"] == 45
    assert kwargs["headers"] is None
    assert kwargs["json"] == body


@pytest.mark.usefixtures("llm_enabled")
def test_get_transcription_forwards_audio_untouched():
    body = _transcription_body()
    response = MagicMock()
    response.json.return_value = {"text": "ok"}

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response) as mock_post, \
            patch("kairon.shared.utils.Utility.environment", LLM_ENV):
        CallbackScriptUtility.get_transcription("openrouter", body, "bot123")

    sent = mock_post.call_args.kwargs["json"]["transcription_request"]["input_audio"]
    assert sent == {"data": AUDIO_B64, "format": "ogg"}
    assert sent["data"] is body["transcription_request"]["input_audio"]["data"]


@pytest.mark.usefixtures("llm_enabled")
def test_get_transcription_audio_url_input():
    body = {"transcription_request": {"model": "m", "input_audio": {"url": "https://x/a.mp3"}}, "user": "u"}
    response = MagicMock()
    response.json.return_value = {"text": "ok"}

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response) as mock_post, \
            patch("kairon.shared.utils.Utility.environment", LLM_ENV):
        CallbackScriptUtility.get_transcription("openrouter", body, "bot123")

    assert mock_post.call_args.kwargs["json"]["transcription_request"]["input_audio"] == {"url": "https://x/a.mp3"}


@pytest.mark.usefixtures("llm_enabled")
def test_get_transcription_request_id_header():
    from kairon.shared.request_context import REQUEST_ID_HEADER
    response = MagicMock()
    response.json.return_value = {"text": "ok"}

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response) as mock_post, \
            patch("kairon.shared.utils.Utility.environment", LLM_ENV), \
            patch("kairon.shared.pyscript.callback_pyscript_utils.get_request_id", return_value="req-1"):
        CallbackScriptUtility.get_transcription("openrouter", _transcription_body(), "bot123")

    assert mock_post.call_args.kwargs["headers"] == {REQUEST_ID_HEADER: "req-1"}


@pytest.mark.usefixtures("llm_enabled")
def test_get_transcription_bot_is_url_quoted():
    response = MagicMock()
    response.json.return_value = {"text": "ok"}

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response) as mock_post, \
            patch("kairon.shared.utils.Utility.environment", LLM_ENV):
        CallbackScriptUtility.get_transcription("openrouter", _transcription_body(), "bot 1")

    assert mock_post.call_args.kwargs["url"] == "http://fake-llm/bot%201/transcription/openrouter"


@pytest.mark.usefixtures("llm_enabled")
def test_get_transcription_missing_optional_fields():
    body = {"transcription_request": {"model": "m", "input_audio": {"data": AUDIO_B64}}}
    response = MagicMock()
    response.json.return_value = {"text": "ok"}

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response) as mock_post, \
            patch("kairon.shared.utils.Utility.environment", LLM_ENV):
        CallbackScriptUtility.get_transcription("openrouter", body, "bot123")

    assert mock_post.call_args.kwargs["json"] == {
        "transcription_request": body["transcription_request"], "user": None, "invocation": {}}


@pytest.mark.usefixtures("llm_enabled")
def test_get_transcription_http_failure():
    response = MagicMock()
    response.raise_for_status.side_effect = requests.HTTPError("500 Server Error")

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response), \
            patch("kairon.shared.utils.Utility.environment", LLM_ENV):
        with pytest.raises(requests.HTTPError):
            CallbackScriptUtility.get_transcription("openrouter", _transcription_body(), "bot123")

    response.json.assert_not_called()


@pytest.mark.usefixtures("llm_enabled")
def test_get_transcription_request_exception_propagates():
    with patch("kairon.shared.pyscript.safe_httpx.post", side_effect=requests.ConnectionError("down")), \
            patch("kairon.shared.utils.Utility.environment", LLM_ENV):
        with pytest.raises(requests.ConnectionError):
            CallbackScriptUtility.get_transcription("openrouter", _transcription_body(), "bot123")


@pytest.mark.usefixtures("llm_enabled")
def test_get_transcription_invalid_json_response():
    response = MagicMock()
    response.json.side_effect = ValueError("not json")

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response), \
            patch("kairon.shared.utils.Utility.environment", LLM_ENV):
        with pytest.raises(ValueError):
            CallbackScriptUtility.get_transcription("openrouter", _transcription_body(), "bot123")


@pytest.mark.usefixtures("llm_enabled")
def test_get_transcription_default_timeout():
    response = MagicMock()
    response.json.return_value = {"text": "ok"}

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response) as mock_post, \
            patch("kairon.shared.utils.Utility.environment", {"llm": {"url": "http://fake-llm"}}):
        CallbackScriptUtility.get_transcription("openrouter", _transcription_body(), "bot123")

    assert mock_post.call_args.kwargs["timeout"] == 30


@pytest.mark.usefixtures("llm_enabled")
def test_get_completion_success():
    body = {"messages": [{"role": "user", "content": "hi"}], "user": "test_user"}
    response = MagicMock()
    response.json.return_value = {"content": "hello"}

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response) as mock_post, \
            patch("kairon.shared.utils.Utility.environment", LLM_ENV), \
            patch("kairon.shared.pyscript.callback_pyscript_utils.get_request_id", return_value=None):
        result = CallbackScriptUtility.get_completion("openrouter", body, "bot123")

    assert result == {"content": "hello"}
    response.raise_for_status.assert_called_once()
    kwargs = mock_post.call_args.kwargs
    assert kwargs["url"] == "http://fake-llm/bot123/completion/openrouter"
    assert kwargs["timeout"] == 45
    assert kwargs["headers"] is None
    assert kwargs["json"] == body


@pytest.mark.usefixtures("llm_enabled")
def test_get_completion_request_id_header():
    from kairon.shared.request_context import REQUEST_ID_HEADER
    response = MagicMock()
    response.json.return_value = {"content": "ok"}

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response) as mock_post, \
            patch("kairon.shared.utils.Utility.environment", LLM_ENV), \
            patch("kairon.shared.pyscript.callback_pyscript_utils.get_request_id", return_value="req-1"):
        CallbackScriptUtility.get_completion("openrouter", {"messages": []}, "bot123")

    assert mock_post.call_args.kwargs["headers"] == {REQUEST_ID_HEADER: "req-1"}


def test_llm_type_path_never_reaches_the_request():
    with patch("kairon.shared.pyscript.safe_httpx.post") as mock_post:
        with pytest.raises(AppException, match="LLM type is not allowed"):
            CallbackScriptUtility.extract_data("src", llm_type="../../VICTIM/completion/openai", bot="LOCKED")
        with pytest.raises(AppException, match="LLM type is not allowed"):
            CallbackScriptUtility.get_completion("../../VICTIM", {}, "LOCKED")
        with pytest.raises(AppException, match="LLM type is not allowed"):
            CallbackScriptUtility.get_decision("../x", {}, "LOCKED")
        with pytest.raises(AppException, match="LLM type is not allowed"):
            CallbackScriptUtility.get_transcription("open router", {}, "LOCKED")
    mock_post.assert_not_called()

    with patch("kairon.shared.pyscript.safe_httpx.request") as mock_request:
        with pytest.raises(AppException, match="LLM type is not allowed"):
            CallbackScriptUtility.process_instruction(
                ["x"], "prompt {document}", "embedding", "model", llm_type="../x", bot="LOCKED"
            )
    mock_request.assert_not_called()


@pytest.mark.usefixtures("llm_enabled")
def test_get_completion_bot_is_url_quoted():
    response = MagicMock()
    response.json.return_value = {}

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response) as mock_post, \
            patch("kairon.shared.utils.Utility.environment", LLM_ENV):
        CallbackScriptUtility.get_completion("openrouter", {}, "bot 1")

    assert mock_post.call_args.kwargs["url"] == "http://fake-llm/bot%201/completion/openrouter"


@pytest.mark.usefixtures("llm_enabled")
def test_get_completion_default_timeout():
    response = MagicMock()
    response.json.return_value = {}

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response) as mock_post, \
            patch("kairon.shared.utils.Utility.environment", {"llm": {"url": "http://fake-llm"}}):
        CallbackScriptUtility.get_completion("openrouter", {}, "bot123")

    assert mock_post.call_args.kwargs["timeout"] == 30


@pytest.mark.usefixtures("llm_enabled")
def test_get_completion_http_failure():
    response = MagicMock()
    response.raise_for_status.side_effect = requests.HTTPError("500 Server Error")

    with patch("kairon.shared.pyscript.safe_httpx.post", return_value=response), \
            patch("kairon.shared.utils.Utility.environment", LLM_ENV):
        with pytest.raises(requests.HTTPError):
            CallbackScriptUtility.get_completion("openrouter", {}, "bot123")

    response.json.assert_not_called()


@pytest.mark.usefixtures("llm_enabled")
def test_get_completion_request_exception_propagates():
    with patch("kairon.shared.pyscript.safe_httpx.post", side_effect=requests.ConnectionError("down")), \
            patch("kairon.shared.utils.Utility.environment", LLM_ENV):
        with pytest.raises(requests.ConnectionError):
            CallbackScriptUtility.get_completion("openrouter", {}, "bot123")


@pytest.mark.parametrize("method,body", [
    ("get_completion", {"messages": []}),
    ("get_transcription", {"transcription_request": {}}),
])
def test_llm_calls_disabled_when_faq_disabled(method, body):
    settings = {"llm_settings": {"enable_faq": False}}

    with patch("kairon.shared.pyscript.callback_pyscript_utils.ActionUtility.get_bot_settings",
               return_value=settings), \
            patch("kairon.shared.pyscript.safe_httpx.post") as mock_post, \
            patch("kairon.shared.utils.Utility.environment", LLM_ENV):
        with pytest.raises(AppException, match="LLM/FAQ feature is disabled for this bot!"):
            getattr(CallbackScriptUtility, method)("openrouter", body, "bot123")

    mock_post.assert_not_called()


class TestGetOrderDetails:

    def test_get_order_details_success(self):
        order_data = {
            "_id": "order_abc123",
            "bot": "test_bot",
            "status": "placed",
            "order_details": {"items": [{"name": "Pizza", "qty": 2}]},
            "additional_info": {},
        }
        with patch(
            "kairon.shared.data.customer_order_processor.CustomerOrderProcessor.get_order",
            return_value=order_data,
        ) as mock_get:
            result = PyscriptSharedUtility.get_order_details(order_id="order_abc123", bot="test_bot")
        mock_get.assert_called_once_with(bot="test_bot", order_id="order_abc123")
        assert result == order_data

    def test_get_order_details_missing_bot_raises(self):
        with pytest.raises(Exception, match="Missing bot id"):
            PyscriptSharedUtility.get_order_details(order_id="order_abc123")

    def test_get_order_details_not_found_raises(self):
        with patch(
            "kairon.shared.data.customer_order_processor.CustomerOrderProcessor.get_order",
            side_effect=AppException("Order not found"),
        ):
            with pytest.raises(AppException, match="Order not found"):
                PyscriptSharedUtility.get_order_details(order_id="nonexistent", bot="test_bot")


class TestGetCustomerDetails:

    def test_get_customer_details_success(self):
        customer_data = {
            "_id": "cust_xyz",
            "bot": "test_bot",
            "sender_id": "***masked***",
            "persona_type": "fnb",
            "additional_info": {"name": "Alice"},
        }
        with patch(
            "kairon.shared.data.customer_order_processor.CustomerOrderProcessor.get_customer",
            return_value=customer_data,
        ) as mock_get:
            result = PyscriptSharedUtility.get_customer_details(sender_id="enc_sender_id", bot="test_bot")
        mock_get.assert_called_once_with(bot="test_bot", sender_id="enc_sender_id")
        assert result == customer_data

    def test_get_customer_details_missing_bot_raises(self):
        with pytest.raises(Exception, match="Missing bot id"):
            PyscriptSharedUtility.get_customer_details(sender_id="enc_sender_id")

    def test_get_customer_details_not_found_raises(self):
        with patch(
            "kairon.shared.data.customer_order_processor.CustomerOrderProcessor.get_customer",
            side_effect=AppException("Customer not found"),
        ):
            with pytest.raises(AppException, match="Customer not found"):
                PyscriptSharedUtility.get_customer_details(sender_id="enc_sender_id", bot="test_bot")


class TestUpsertCustomer:

    def test_upsert_customer_success(self):
        customer_data = {
            "_id": "cust_001",
            "bot": "test_bot",
            "sender_id": "***masked***",
            "persona_type": "fnb",
            "additional_info": {"name": "Alice"},
        }
        with patch(
            "kairon.shared.data.customer_order_processor.CustomerOrderProcessor.upsert_customer",
            return_value=customer_data,
        ) as mock_upsert:
            result = PyscriptSharedUtility.upsert_customer(
                sender_id="enc_id", persona_type="fnb",
                payload={"name": "Alice"}, bot="test_bot"
            )
        mock_upsert.assert_called_once_with(
            bot="test_bot", sender_id="enc_id", persona_type="fnb", payload={"name": "Alice"}
        )
        assert result == customer_data

    def test_upsert_customer_default_empty_payload(self):
        with patch(
            "kairon.shared.data.customer_order_processor.CustomerOrderProcessor.upsert_customer",
            return_value={"_id": "cust_002"},
        ) as mock_upsert:
            PyscriptSharedUtility.upsert_customer(sender_id="enc_id", bot="test_bot")
        mock_upsert.assert_called_once_with(
            bot="test_bot", sender_id="enc_id", persona_type=None, payload={}
        )

    def test_upsert_customer_missing_bot_raises(self):
        with pytest.raises(Exception, match="Missing bot id"):
            PyscriptSharedUtility.upsert_customer(sender_id="enc_id")

    def test_upsert_customer_propagates_app_exception(self):
        with patch(
            "kairon.shared.data.customer_order_processor.CustomerOrderProcessor.upsert_customer",
            side_effect=AppException("Customer with this identifier already exists for this bot"),
        ):
            with pytest.raises(AppException, match="already exists"):
                PyscriptSharedUtility.upsert_customer(
                    sender_id="enc_id", bot="test_bot", payload={}
                )


class TestUpdateOrder:

    def test_update_order_success(self):
        updated_order = {
            "_id": "order_001",
            "bot": "test_bot",
            "status": "placed",
            "order_details": {"items": [{"name": "Burger", "qty": 1}], "amount": 150},
            "additional_info": {"notes": "no onions"},
        }
        with patch(
            "kairon.shared.data.customer_order_processor.CustomerOrderProcessor.update_order",
            return_value=updated_order,
        ) as mock_update:
            result = PyscriptSharedUtility.update_order(
                order_id="order_001",
                payload={"order_details": {"items": [{"name": "Burger", "qty": 1}], "amount": 150},
                         "additional_info": {"notes": "no onions"}},
                bot="test_bot",
            )
        mock_update.assert_called_once_with(
            bot="test_bot", order_id="order_001",
            payload={"order_details": {"items": [{"name": "Burger", "qty": 1}], "amount": 150},
                     "additional_info": {"notes": "no onions"}},
        )
        assert result == updated_order

    def test_update_order_partial_payload(self):
        with patch(
            "kairon.shared.data.customer_order_processor.CustomerOrderProcessor.update_order",
            return_value={"_id": "order_002"},
        ) as mock_update:
            PyscriptSharedUtility.update_order(
                order_id="order_002",
                payload={"additional_info": {"delivery": "asap"}},
                bot="test_bot",
            )
        mock_update.assert_called_once_with(
            bot="test_bot", order_id="order_002",
            payload={"additional_info": {"delivery": "asap"}},
        )

    def test_update_order_missing_bot_raises(self):
        with pytest.raises(Exception, match="Missing bot id"):
            PyscriptSharedUtility.update_order(order_id="order_001", payload={})

    def test_update_order_not_found_raises(self):
        with patch(
            "kairon.shared.data.customer_order_processor.CustomerOrderProcessor.update_order",
            side_effect=AppException("Order not found"),
        ):
            with pytest.raises(AppException, match="Order not found"):
                PyscriptSharedUtility.update_order(
                    order_id="nonexistent", payload={}, bot="test_bot"
                )


class TestUpdateOrderStatus:
    def test_update_order_status_success(self):
        expected = {"order_id": "order_001", "status": "confirmed"}
        with patch(
            "kairon.shared.data.customer_order_processor.CustomerOrderProcessor.update_order_status",
            return_value=expected,
        ) as mock_fn:
            result = PyscriptSharedUtility.update_order_status(
                order_id="order_001", new_status="confirmed", bot="test_bot"
            )
            mock_fn.assert_called_once_with(bot="test_bot", order_id="order_001", new_status="confirmed")
            assert result == expected

    def test_update_order_status_missing_bot_raises(self):
        with pytest.raises(Exception, match="Missing bot id"):
            PyscriptSharedUtility.update_order_status(order_id="order_001", new_status="confirmed")

    def test_update_order_status_invalid_transition_raises(self):
        with patch(
            "kairon.shared.data.customer_order_processor.CustomerOrderProcessor.update_order_status",
            side_effect=AppException("Invalid transition: placed → completed. Allowed: ['confirmed', 'cancelled']"),
        ):
            with pytest.raises(AppException, match="Invalid transition"):
                PyscriptSharedUtility.update_order_status(
                    order_id="order_001", new_status="completed", bot="test_bot"
                )

    def test_update_order_status_not_found_raises(self):
        with patch(
            "kairon.shared.data.customer_order_processor.CustomerOrderProcessor.update_order_status",
            side_effect=AppException("Order not found"),
        ):
            with pytest.raises(AppException, match="Order not found"):
                PyscriptSharedUtility.update_order_status(
                    order_id="nonexistent", new_status="confirmed", bot="test_bot"
                )

def _schedule_env(monkeypatch, pending=0):
    monkeypatch.setattr(mod, "uuid7", dummy_uuid7)
    monkeypatch.setattr(CallbackConfig, "get_entry", lambda bot, name: {"pyscript_code": "dummy_code"})
    dummy_executor = type("DummyExecutor", (), {"execute_task": dummy_execute_task})()
    monkeypatch.setattr(ExecutorFactory, "get_executor_for_data", lambda data: dummy_executor)
    monkeypatch.setattr(DateTrigger, "__init__", lambda self, run_date, **kwargs: setattr(self, "run_date", run_date))
    monkeypatch.setattr(DateTrigger, "get_next_fire_time", lambda self, a, b: datetime(2025, 1, 2, tzinfo=timezone.utc))
    monkeypatch.setattr(Utility, "environment", {
        'database': {'url': 'mongodb://dummy'},
        'events': {'queue': {'name': 'dummy_db'}, 'scheduler': {'collection': 'c'}, 'server_url': 'http://s'},
    })
    collection = DummyCollection()
    collection.pending = pending
    monkeypatch.setattr(MongoClient, "__init__", lambda self, url: None)
    monkeypatch.setattr(MongoClient, "get_database", lambda self, name: DummyDB(collection))
    monkeypatch.setattr(ActionUtility, "execute_http_request", lambda url, method, **kwargs: {"success": True})
    monkeypatch.setattr(CallbackScriptUtility, "datetime_to_utc_timestamp", lambda dt: 1)
    return collection


def test_add_schedule_job_pending_cap(monkeypatch):
    _schedule_env(monkeypatch, pending=100)
    with pytest.raises(AppException, match="Too many pending"):
        CallbackScriptUtility.add_schedule_job("a", datetime(2025, 1, 1, tzinfo=timezone.utc), {}, "UTC", bot="b")


def test_add_schedule_job_pins_caller_identity(monkeypatch):
    collection = _schedule_env(monkeypatch)
    CallbackScriptUtility.add_schedule_job(
        "a", datetime(2025, 1, 1, tzinfo=timezone.utc), {"sender_id": "evil", "channel": "evil"}, "UTC",
        bot="b", sender_id="real", channel="whatsapp")
    job = pickle.loads(collection.inserted["job_state"])
    assert job["args"][2]["predefined_objects"]["sender_id"] == "real"
    assert job["args"][2]["predefined_objects"]["channel"] == "whatsapp"

import os
import uuid
from datetime import datetime, timedelta
from unittest.mock import patch, MagicMock

import mongomock
import pytest
from bson import ObjectId
from mongoengine import connect, ValidationError, DoesNotExist
from pymongo.uri_parser import parse_uri

from kairon.exceptions import AppException
from kairon.shared.chat.broadcast.data_objects import MessageBroadcastLogs, MessageBroadcastSettings
from kairon.shared.chat.broadcast.processor import MessageBroadcastProcessor
from kairon.shared.data.constant import STATUSES
from kairon.shared.data.data_objects import BotSettings
from kairon.shared.utils import Utility


class TestMessageBroadcastProcessor:

    @pytest.fixture(autouse=True, scope='class')
    def setup(self):
        os.environ["system_file"] = "./tests/testing_data/system.yaml"
        Utility.load_environment()
        Utility.load_system_metadata()
        db_url = Utility.environment['database']["url"]
        pytest.db_url = db_url
        connect(**Utility.mongoengine_connection(Utility.environment['database']["url"]))

    def test_add_scheduler_task_channel_not_configured(self):
        bot = "test_achedule"
        user = "test_user"
        config = {
            "name": "first_scheduler",
            "connector_type": "whatsapp",
            "scheduler_config": {
                "expression_type": "cron",
                "schedule": "57 22 * * *"
            },
            "recipients_config": {
                "recipient_type": "static",
                "recipients": "918958030541, "
            },
            "template_config": [
                {
                    "template_type": "static",
                    "template_id": "brochure_pdf",
                    "namespace": "13b1e228_4a08_4d19_a0da_cdb80bc76380",
                }
            ]
        }
        with pytest.raises(AppException, match=f"Channel 'whatsapp' not configured!"):
            MessageBroadcastProcessor.add_scheduled_task(bot, user, config)

    @patch("kairon.shared.utils.Utility.is_exist", autospec=True)
    def test_add_scheduled_task(self, mock_channel_config):
        bot = "test_achedule"
        user = "test_user"
        config = {
            "name": "first_scheduler", "broadcast_type": "static",
            "connector_type": "whatsapp",
            "scheduler_config": {
                "expression_type": "cron",
                "schedule": "57 22 * * *",
                "timezone": "Asia/Kolkata"
            },
            "recipients_config": {
                "recipients": "918958030541, "
            },
            "template_config": [
                {
                    "template_id": "brochure_pdf",
                }
            ]
        }
        assert MessageBroadcastProcessor.add_scheduled_task(bot, user, config)

    def test_add_scheduler_exists(self):
        bot = "test_achedule"
        user = "test_user"
        config = {
            "name": "first_scheduler", "broadcast_type": "static",
            "connector_type": "whatsapp",
            "scheduler_config": {
                "expression_type": "cron",
                "schedule": "57 22 * * *"
            },
            "recipients_config": {
                "recipients": "918958030541, "
            },
            "template_config": [
                {
                    "template_id": "brochure_pdf",
                }
            ]
        }
        with pytest.raises(AppException, match=f"Schedule with name '{config['name']}' exists!"):
            MessageBroadcastProcessor.add_scheduled_task(bot, user, config)

    @patch("kairon.shared.utils.Utility.is_exist", autospec=True)
    def test_add_scheduler_one_time_trigger(self, mock_channel_config):
        bot = "test_achedule"
        user = "test_user"
        config = {
            "name": "second_scheduler", "broadcast_type": "static",
            "connector_type": "slack",
            "recipients_config": {
                "recipients": "918958030541, "
            },
            "template_config": [
                {
                    "template_id": "brochure_pdf",
                }
            ]
        }
        assert MessageBroadcastProcessor.add_scheduled_task(bot, user, config)

    @patch("kairon.shared.utils.Utility.is_exist", autospec=True)
    def test_add_scheduler_one_time_trigger_errors(self, mock_channel_config):
        bot = "test_achedule"
        user = "test_user"
        config = {
            "name": "test_add_scheduler_one_time_trigger_errors", "broadcast_type": "static",
            "connector_type": "slack",
        }
        with pytest.raises(ValidationError, match="recipients_config and template_config is required for static broadcasts!"):
            MessageBroadcastProcessor.add_scheduled_task(bot, user, config)

        config = {
            "name": "test_add_scheduler_one_time_trigger_errors", "broadcast_type": "dynamic",
            "recipients_config": {
                "recipients": "918958030541, "
            }, "connector_type": "slack",
        }
        with pytest.raises(ValidationError, match="pyscript is required for dynamic broadcasts!"):
            MessageBroadcastProcessor.add_scheduled_task(bot, user, config)

    @patch("kairon.shared.utils.Utility.is_exist", autospec=True)
    def test_add_scheduled_task_invalid_schedule(self, mock_channel_config):
        bot = "test_achedule"
        user = "test_user"
        config = {
            "name": "third_scheduler", "broadcast_type": "static",
            "connector_type": "whatsapp",
            "scheduler_config": {
                "expression_type": "cron",
                "schedule": "* * * * *",
                "timezone": "Asia/Calcutta"
            },
            "recipients_config": {
                "recipients": "918958030541, "
            },
            "template_config": [
                {
                    "template_id": "brochure_pdf",
                }
            ]
        }
        with pytest.raises(ValidationError, match=f"Recurrence interval must be at least 86340 seconds!"):
            MessageBroadcastProcessor.add_scheduled_task(bot, user, config)

        config["scheduler_config"]["schedule"] = ""
        with pytest.raises(ValidationError, match="Invalid cron expression: ''"):
            MessageBroadcastProcessor.add_scheduled_task(bot, user, config)

    @patch("kairon.shared.utils.Utility.is_exist", autospec=True)
    def test_update_scheduled_task(self, mock_channel_config):
        bot = "test_achedule"
        user = "test_user"
        config = {
            "name": "first_scheduler", "broadcast_type": "dynamic",
            "connector_type": "whatsapp",
            "scheduler_config": {
                "expression_type": "cron",
                "schedule": "30 22 5 * *",
                "timezone": "Asia/Kolkata"
            },
            "pyscript": "send_msg('template_name', '9876543210')"
        }
        first_scheduler_config = list(MessageBroadcastProcessor.list_settings(bot, name="first_scheduler"))[0]
        assert first_scheduler_config

        MessageBroadcastProcessor.update_scheduled_task(first_scheduler_config["_id"], bot, user, config)

    def test_updated_scheduled_task_not_exists(self):
        bot = "test_achedule"
        user = "test_user"
        config = {
            "name": "first_scheduler", "broadcast_type": "dynamic",
            "connector_type": "whatsapp",
            "scheduler_config": {
                "expression_type": "cron",
                "schedule": "30 22 5 * *"
            },
            "pyscript": "send_msg('template_name', '9876543210')"
        }
        with pytest.raises(AppException, match="Notification settings not found!"):
            MessageBroadcastProcessor.update_scheduled_task(ObjectId().__str__(), bot, user, config)

    def test_update_schedule_invalid_scheduler(self):
        bot = "test_achedule"
        user = "test_user"
        first_scheduler_config = list(MessageBroadcastProcessor.list_settings(bot, name="first_scheduler"))[0]
        assert first_scheduler_config
        first_scheduler_config["scheduler_config"] = None
        with pytest.raises(AppException, match="scheduler_config is required!"):
            MessageBroadcastProcessor.update_scheduled_task(first_scheduler_config["_id"], bot, user, first_scheduler_config)

    def test_get_settings(self):
        bot = "test_achedule"
        settings = list(MessageBroadcastProcessor.list_settings(bot))
        config_id = settings[0].pop("_id")
        assert isinstance(config_id, str)
        config_id = settings[1].pop("_id")
        assert isinstance(config_id, str)
        settings[0].pop("timestamp")
        settings[1].pop("timestamp")
        assert settings == [{'name': 'first_scheduler', 'connector_type': 'whatsapp', 'bsp_type': '360dialog',
                             "broadcast_type": "dynamic", 'retry_count': 0, 'collection_config': {},
                             'scheduler_config': {'expression_type': 'cron', 'schedule': '30 22 5 * *',
                                                  "timezone": "Asia/Kolkata"},
                             "pyscript": "send_msg('template_name', '9876543210')", "template_config": [],
                             'bot': 'test_achedule', 'user': 'test_user', 'status': True},
                            {'name': 'second_scheduler', 'connector_type': 'slack', 'collection_config': {}, 'bsp_type': '360dialog',
                            'recipients_config': {'recipients': '918958030541,'}, 'retry_count': 0,
                             "broadcast_type": "static", 'template_config': [{'template_id': 'brochure_pdf', 'language': 'en'}],
                             'bot': 'test_achedule', 'user': 'test_user', 'status': True}]

        setting = MessageBroadcastProcessor.get_settings(config_id, bot)
        assert isinstance(setting.pop("_id"), str)
        setting.pop("timestamp")
        assert setting == {'name': 'second_scheduler', 'connector_type': 'slack', 'retry_count': 0,
                           'collection_config': {}, 'bsp_type': '360dialog',
                           'recipients_config': {'recipients': '918958030541,'}, 'broadcast_type': 'static',
                           'template_config': [{'template_id': 'brochure_pdf', "language": "en"}],
                           'bot': 'test_achedule', 'user': 'test_user', 'status': True}

    def test_get_settings_not_found(self):
        bot = "test_schedule"
        assert [] == list(MessageBroadcastProcessor.list_settings(bot, name="first_scheduler"))

        with pytest.raises(AppException, match="Notification settings not found!"):
            MessageBroadcastProcessor.get_settings(ObjectId().__str__(), bot)

    def test_delete_schedule(self):
        bot = "test_achedule"
        first_scheduler_config = list(MessageBroadcastProcessor.list_settings(bot, name="first_scheduler"))[0]
        MessageBroadcastProcessor.delete_task(first_scheduler_config["_id"], bot, False)

        settings = list(MessageBroadcastProcessor.list_settings(bot, status=True))
        config_id = settings[0].pop("_id")
        assert isinstance(config_id, str)
        settings[0].pop("timestamp")
        assert settings == [{'name': 'second_scheduler', 'connector_type': 'slack',
                             "broadcast_type": "static", 'collection_config': {}, 'bsp_type': '360dialog',
                             'recipients_config': {'recipients': '918958030541,'}, 'retry_count': 0,
                             'template_config': [{'template_id': 'brochure_pdf', "language": "en"}],
                             'bot': 'test_achedule', 'user': 'test_user', 'status': True}]

        settings = list(MessageBroadcastProcessor.list_settings(bot, status=False))
        config_id = settings[0].pop("_id")
        assert isinstance(config_id, str)
        settings[0].pop("timestamp")
        assert settings == [{'name': 'first_scheduler', 'connector_type': 'whatsapp',
                             "broadcast_type": "dynamic", "template_config": [], 'collection_config': {},
                             'bsp_type': '360dialog',
                             'scheduler_config': {'expression_type': 'cron', 'schedule': '30 22 5 * *', "timezone": "Asia/Kolkata"},
                             "pyscript": "send_msg('template_name', '9876543210')", 'retry_count': 0,
                             'bot': 'test_achedule', 'user': 'test_user', 'status': False}]

    def test_delete_schedule_not_exists(self):
        bot = "test_achedule"
        with pytest.raises(AppException, match="Notification settings not found!"):
            MessageBroadcastProcessor.delete_task(ObjectId().__str__(), bot)

        with pytest.raises(AppException, match="Notification settings not found!"):
            MessageBroadcastProcessor.delete_task(ObjectId().__str__(), bot, True)

    @patch("kairon.shared.utils.Utility.is_exist", autospec=True)
    def test_add_scheduled_broadcast_task(self, mock_channel_config):
        bot = "test_schedule"
        user = "test_user"
        config = {
            "name": "schedule_broadcast", "broadcast_type": "dynamic",
            "connector_type": "whatsapp",
            "scheduler_config": {
                "expression_type": "cron",
                "schedule": "57 22 * * *",
                "timezone": "Asia/Kolkata"
            },
            "pyscript": "send_msg('template_name', '9876543210')"
        }
        message_broadcast_id = MessageBroadcastProcessor.add_scheduled_task(bot, user, config)
        assert message_broadcast_id

    def test_get_broadcast_settings_scheduled(self):
        bot = "test_schedule"
        settings = list(MessageBroadcastProcessor.list_settings(bot))
        config_id = settings[0].pop("_id")
        assert isinstance(config_id, str)
        settings[0].pop("timestamp")
        assert settings == [
            {
                'name': 'schedule_broadcast',
                'connector_type': 'whatsapp',
                "broadcast_type": "dynamic",
                'collection_config': {},
                'bsp_type': '360dialog',
                'retry_count': 0,
                'scheduler_config': {
                    'expression_type': 'cron',
                    'schedule': '57 22 * * *',
                    "timezone": "Asia/Kolkata"
                },
                "pyscript": "send_msg('template_name', '9876543210')",
                "template_config": [],
                'bot': 'test_schedule',
                'user': 'test_user',
                'status': True
            }
        ]

        setting = MessageBroadcastProcessor.get_settings(config_id, bot)
        assert isinstance(setting.pop("_id"), str)
        setting.pop("timestamp")
        assert setting == {
            'name': 'schedule_broadcast',
            'connector_type': 'whatsapp',
            "broadcast_type": "dynamic",
            'collection_config': {},
            'bsp_type': '360dialog',
            'retry_count': 0,
            'scheduler_config': {
                'expression_type': 'cron',
                'schedule': '57 22 * * *',
                "timezone": "Asia/Kolkata"
            },
            "pyscript": "send_msg('template_name', '9876543210')",
            "template_config": [],
            'bot': 'test_schedule',
            'user': 'test_user',
            'status': True
        }
    @patch("kairon.shared.utils.Utility.is_exist", autospec=True)
    def test_add_one_time_scheduler_success(self, mock_channel_config):
        bot = "test_schedule"
        user = "test_user"
        config = {
            "name": "one_time_scheduler_success",
            "broadcast_type": "static",
            "connector_type": "whatsapp",
            "scheduler_config": {
                "schedule": "2099-12-31T23:59:59",
                "timezone": "Asia/Kolkata",
                "expression_type":"epoch"
            },
            "recipients_config": {"recipients": "918958030541,"},
            "template_config": [{"template_id": "brochure_pdf"}],
        }
        result = MessageBroadcastProcessor.add_scheduled_task(bot, user, config)
        assert result


    @patch("kairon.shared.utils.Utility.is_exist", autospec=True)
    def test_add_one_time_scheduler_with_unkniwn_timezone(self, mock_channel_config):
        bot = "test_schedule"
        user = "test_user"
        config = {
            "name": "missing_run_at",
            "broadcast_type": "static",
            "connector_type": "whatsapp",
            "scheduler_config": {
                # missing run_at
                "expression_type": "epoch",
                "timezone": "xyvcd cdw ",
            },
            "recipients_config": {"recipients": "918958030541,"},
            "template_config": [{"template_id": "brochure_pdf"}],
        }
        with pytest.raises(ValidationError, match="Unknown timezone: xyvcd cdw"):
            MessageBroadcastProcessor.add_scheduled_task(bot, user, config)


    @patch("kairon.shared.utils.Utility.is_exist", autospec=True)
    def test_update_one_time_scheduler_success(self, mock_channel_config):
        bot = "test_schedule"
        user = "test_user"
        config = {
            "name": "updated_one_time_scheduler",
            "broadcast_type": "static",
            "connector_type": "whatsapp",
            "scheduler_config": {
                "expression_type":"epoch",
                "schedule": 4095161400,
                "timezone": "Asia/Kolkata",
            },
            "recipients_config": {"recipients": "918958030541,"},
            "template_config": [{"template_id": "brochure_pdf"}],
        }

        existing_config = list(MessageBroadcastProcessor.list_settings(bot))[0]
        assert existing_config

        # Perform update
        MessageBroadcastProcessor.update_scheduled_task(
            existing_config["_id"], bot, user, config
        )

        updated = MessageBroadcastProcessor.get_settings(existing_config["_id"], bot)
        assert updated["name"] == config["name"]
        assert updated["scheduler_config"]["timezone"] == "Asia/Kolkata"


    @patch("kairon.shared.utils.Utility.is_exist", autospec=True)
    def test_update_one_time_scheduler_missing_config(self, mock_channel_config):
        bot = "test_schedule"
        user = "test_user"
        config = {
            "name": "missing_one_time_config",
            "broadcast_type": "static",
            "connector_type": "whatsapp",
            # missing one_time_scheduler_config
        }

        existing_config = list(MessageBroadcastProcessor.list_settings(bot))[0]
        assert existing_config

        with pytest.raises(AppException, match="scheduler_config is required!"):
            MessageBroadcastProcessor.update_scheduled_task(
                existing_config["_id"], bot, user, config
            )

    @patch("kairon.shared.utils.Utility.is_exist", autospec=True)
    def test_update_one_time_scheduler_with_invalid_epoch(self, mock_channel_config):
        bot = "test_schedule"
        user = "test_user"
        config = {
            "name": "updated_one_time_scheduler",
            "broadcast_type": "static",
            "connector_type": "whatsapp",
            "scheduler_config": {
                "expression_type":"epoch",
                "schedule": "mayank",
                "timezone": "Asia/Kolkata",
            },
            "recipients_config": {"recipients": "918958030541,"},
            "template_config": [{"template_id": "brochure_pdf"}],
        }

        existing_config = list(MessageBroadcastProcessor.list_settings(bot))[0]
        assert existing_config

        with pytest.raises(AppException, match="schedule must be a valid integer epoch time for 'epoch' type"):
            MessageBroadcastProcessor.update_scheduled_task(
                existing_config["_id"], bot, user, config
            )

    def test_update_retry_count_settings_not_found(self):
        notification_id = "test_notification_id"
        bot = "test_bot"
        user = "test_user"
        retry_count = 3

        with patch("kairon.shared.chat.broadcast.data_objects.MessageBroadcastSettings.objects") as mock_objects:
            mock_queryset = MagicMock()
            mock_queryset.get.side_effect = DoesNotExist("Not found")
            mock_objects.return_value = mock_queryset

            with pytest.raises(AppException, match="Notification settings not found!"):
                MessageBroadcastProcessor.update_retry_count(
                    notification_id=notification_id,
                    bot=bot,
                    user=user,
                    retry_count=retry_count
                )

    def test_get_broadcast_logs_uses_bot_settings_limit(self):
        bot = "test_broadcast_limit_bot"
        BotSettings.objects(bot=bot).delete()
        BotSettings(bot=bot, user="test_user", max_template_per_broadcast=3).save()

        with patch.object(MessageBroadcastProcessor, "get_excluded_projection",
                          wraps=MessageBroadcastProcessor.get_excluded_projection) as spy:
            MessageBroadcastProcessor.get_broadcast_logs(bot)
            spy.assert_called_once_with(bot)

    def test_get_broadcast_logs_default_limit_when_no_bot_settings(self):
        bot = "test_no_settings_limit_bot"
        BotSettings.objects(bot=bot).delete()

        assert MessageBroadcastProcessor._get_max_template_limit(bot) == 5

        with patch.object(MessageBroadcastProcessor, "get_excluded_projection",
                          wraps=MessageBroadcastProcessor.get_excluded_projection) as spy:
            MessageBroadcastProcessor.get_broadcast_logs(bot)
            spy.assert_called_once_with(bot)

    def test_get_excluded_projection_default_limit(self):
        bot = "test_proj_default_limit_bot"
        BotSettings.objects(bot=bot).delete()
        projection = MessageBroadcastProcessor.get_excluded_projection(bot)
        assert projection["_id"] == 0
        assert projection["recipients"] == 0
        assert projection["template_params"] == 0
        for i in range(1, 6):
            assert f"template_params_{i}" in projection
        assert "template_params_6" not in projection

    def test_get_excluded_projection_custom_bot_settings_limit(self):
        bot = "test_proj_custom_limit_bot"
        BotSettings.objects(bot=bot).delete()
        BotSettings(bot=bot, user="test_user", max_template_per_broadcast=3).save()
        projection = MessageBroadcastProcessor.get_excluded_projection(bot)
        for i in range(1, 4):
            assert f"template_params_{i}" in projection
        assert "template_params_4" not in projection

    @patch("kairon.shared.utils.Utility.is_exist", autospec=True)
    def test_add_scheduled_task_template_limit_exceeded(self, mock_channel_config):
        bot = "test_template_limit_bot"
        user = "test_user"
        BotSettings.objects(bot=bot).delete()
        BotSettings(bot=bot, user=user, max_template_per_broadcast=2).save()
        config = {
            "name": "limit_test_broadcast", "broadcast_type": "static",
            "connector_type": "whatsapp",
            "scheduler_config": {"expression_type": "cron", "schedule": "57 22 * * *", "timezone": "Asia/Kolkata"},
            "recipients_config": {"recipients": "919876543210"},
            "template_config": [
                {"template_id": "t1"},
                {"template_id": "t2"},
                {"template_id": "t3"},
            ]
        }
        with pytest.raises(AppException, match="Max template limit per broadcast is 2!"):
            MessageBroadcastProcessor.add_scheduled_task(bot, user, config)

    @patch("kairon.shared.utils.Utility.is_exist", autospec=True)
    def test_add_scheduled_task_template_limit_at_boundary(self, mock_channel_config):
        bot = "test_template_limit_bot"
        user = "test_user"
        config = {
            "name": "limit_boundary_broadcast", "broadcast_type": "static",
            "connector_type": "whatsapp",
            "scheduler_config": {"expression_type": "cron", "schedule": "57 22 * * *", "timezone": "Asia/Kolkata"},
            "recipients_config": {"recipients": "919876543210"},
            "template_config": [
                {"template_id": "t1"},
                {"template_id": "t2"},
            ]
        }
        assert MessageBroadcastProcessor.add_scheduled_task(bot, user, config)

    def test_update_scheduled_task_template_limit_exceeded(self):
        bot = "test_template_limit_bot"
        user = "test_user"
        settings = list(MessageBroadcastProcessor.list_settings(bot))
        notification_id = settings[0]["_id"]
        config = {
            "name": settings[0]["name"],
            "connector_type": "whatsapp",
            "broadcast_type": "static",
            "scheduler_config": {"expression_type": "cron", "schedule": "57 22 * * *", "timezone": "Asia/Kolkata"},
            "recipients_config": {"recipients": "919876543210"},
            "template_config": [
                {"template_id": "t1"},
                {"template_id": "t2"},
                {"template_id": "t3"},
            ]
        }
        with pytest.raises(AppException, match="Max template limit per broadcast is 2!"):
            MessageBroadcastProcessor.update_scheduled_task(notification_id, bot, user, config)

    def test_update_scheduled_task_template_limit_at_boundary(self):
        bot = "test_template_limit_bot"
        user = "test_user"
        settings = list(MessageBroadcastProcessor.list_settings(bot))
        notification_id = settings[0]["_id"]
        config = {
            "name": settings[0]["name"],
            "connector_type": "whatsapp",
            "broadcast_type": "static",
            "scheduler_config": {"expression_type": "cron", "schedule": "57 22 * * *", "timezone": "Asia/Kolkata"},
            "recipients_config": {"recipients": "919876543210"},
            "template_config": [
                {"template_id": "t1"},
                {"template_id": "t2"},
            ]
        }
        MessageBroadcastProcessor.update_scheduled_task(notification_id, bot, user, config)
        updated = MessageBroadcastProcessor.get_settings(notification_id, bot)
        assert len(updated["template_config"]) == 2

    def test_fetch_media_ids_delegates_to_bsp(self):
        bot = "test_fetch_media_ids_bot"
        user = "test_user"
        mock_bsp = MagicMock()
        mock_bsp.fetch_media_ids.return_value = ["media_001", "media_002"]
        with patch(
            "kairon.shared.chat.processor.ChatDataProcessor.get_channel_config",
            return_value={"config": {"bsp_type": "360dialog"}},
        ), patch(
            "kairon.shared.channels.whatsapp.bsp.factory.BusinessServiceProviderFactory.get_instance",
            return_value=lambda b, u: mock_bsp,
        ):
            result = MessageBroadcastProcessor.fetch_media_ids(bot, user)
        assert result == ["media_001", "media_002"]
        mock_bsp.fetch_media_ids.assert_called_once_with(bot)

    def test_fetch_media_ids_defaults_bsp_type(self):
        bot = "test_fetch_media_ids_default_bot"
        user = "test_user"
        mock_bsp = MagicMock()
        mock_bsp.fetch_media_ids.return_value = []
        with patch(
            "kairon.shared.chat.processor.ChatDataProcessor.get_channel_config",
            return_value={"config": {}},
        ), patch(
            "kairon.shared.channels.whatsapp.bsp.factory.BusinessServiceProviderFactory.get_instance",
            return_value=lambda b, u: mock_bsp,
        ) as mock_factory:
            MessageBroadcastProcessor.fetch_media_ids(bot, user)
        mock_factory.assert_called_once_with("360dialog")

    def test_fetch_broadcast_media_ids_delegates_to_bsp(self):
        bot = "test_fetch_broadcast_media_ids_bot"
        user = "test_user"
        mock_bsp = MagicMock()
        mock_bsp.fetch_broadcast_media_ids.return_value = ["bcast_001", "bcast_002"]
        with patch(
            "kairon.shared.chat.processor.ChatDataProcessor.get_channel_config",
            return_value={"config": {"bsp_type": "gupshup"}},
        ), patch(
            "kairon.shared.channels.whatsapp.bsp.factory.BusinessServiceProviderFactory.get_instance",
            return_value=lambda b, u: mock_bsp,
        ):
            result = MessageBroadcastProcessor.fetch_broadcast_media_ids(bot, user)
        assert result == ["bcast_001", "bcast_002"]
        mock_bsp.fetch_broadcast_media_ids.assert_called_once_with(bot)

    def test_fetch_broadcast_media_ids_defaults_bsp_type(self):
        bot = "test_fetch_broadcast_media_ids_default_bot"
        user = "test_user"
        mock_bsp = MagicMock()
        mock_bsp.fetch_broadcast_media_ids.return_value = []
        with patch(
            "kairon.shared.chat.processor.ChatDataProcessor.get_channel_config",
            return_value={"config": {}},
        ), patch(
            "kairon.shared.channels.whatsapp.bsp.factory.BusinessServiceProviderFactory.get_instance",
            return_value=lambda b, u: mock_bsp,
        ) as mock_factory:
            MessageBroadcastProcessor.fetch_broadcast_media_ids(bot, user)
        mock_factory.assert_called_once_with("360dialog")


class TestBroadcastHistoryLifecycle:

    @pytest.fixture(autouse=True, scope='class')
    def setup(self):
        os.environ["system_file"] = "./tests/testing_data/system.yaml"
        Utility.load_environment()
        Utility.load_system_metadata()
        connect(**Utility.mongoengine_connection(Utility.environment['database']["url"]))
        servers = tuple(parse_uri(Utility.get_local_db()["host"])["nodelist"])
        with mongomock.patch(servers=servers):
            yield

    @pytest.fixture(autouse=True)
    def cleanup(self):
        self.run_id = uuid.uuid4().hex[:8]
        self.bots = []
        yield
        coll = MessageBroadcastProcessor.get_db_client("flattened_conversations")
        for bot in self.bots:
            coll.delete_many({"bot": bot})
            MessageBroadcastLogs.objects(bot=bot).delete()

    def _bot(self, name):
        bot = f"{name}_{self.run_id}"
        self.bots.append(bot)
        return bot

    @staticmethod
    def _history(bot, message_id, status):
        coll = MessageBroadcastProcessor.get_db_client("flattened_conversations")
        MessageBroadcastProcessor.log_broadcast_in_conversation_history(
            template_id="tmpl", contact="919000000000", template_params=[], template=[],
            status=status, mongo_client=coll, bot=bot, message_id=message_id, reference_id="ref_1")
        return coll

    @pytest.mark.parametrize("status,errors,expected", [
        ("sent", None, STATUSES.SUCCESS.value),
        ("delivered", [], STATUSES.SUCCESS.value),
        ("read", None, STATUSES.SUCCESS.value),
        ("failed", None, STATUSES.FAIL.value),
        ("sent", [{"code": 131049}], STATUSES.FAIL.value),
        (None, None, None),
    ])
    def test_get_history_status_for_webhook(self, status, errors, expected):
        assert MessageBroadcastProcessor.get_history_status_for_webhook(status, errors) == expected

    def test_history_upsert_is_idempotent(self):
        bot = self._bot("test_history_upsert_is_idempotent")
        coll = self._history(bot, "wamid.1", STATUSES.INITIATED.value)
        self._history(bot, "wamid.1", STATUSES.INITIATED.value)
        rows = list(coll.find({"bot": bot, "type": "broadcast", "message_id": "wamid.1"}))
        assert len(rows) == 1
        assert rows[0]["reference_id"] == "ref_1"
        assert rows[0]["status"] == STATUSES.INITIATED.value

    @pytest.mark.parametrize("current,target,expected_modified,expected_status", [
        (STATUSES.INITIATED.value, STATUSES.SUCCESS.value, 1, STATUSES.SUCCESS.value),
        (STATUSES.FAIL.value, STATUSES.SUCCESS.value, 1, STATUSES.SUCCESS.value),
        (STATUSES.INITIATED.value, STATUSES.FAIL.value, 1, STATUSES.FAIL.value),
        (STATUSES.SUCCESS.value, STATUSES.FAIL.value, 0, STATUSES.SUCCESS.value),
        (STATUSES.SUCCESS.value, STATUSES.SUCCESS.value, 0, STATUSES.SUCCESS.value),
        (STATUSES.FAIL.value, STATUSES.FAIL.value, 0, STATUSES.FAIL.value),
    ])
    def test_update_broadcast_history_status_transitions(self, current, target, expected_modified, expected_status):
        bot = self._bot(f"test_history_transition_{current}_{target}")
        coll = self._history(bot, "wamid.2", current)
        modified = MessageBroadcastProcessor.update_broadcast_history_status(bot, "wamid.2", target)
        assert modified == expected_modified
        assert coll.find_one({"bot": bot, "message_id": "wamid.2"})["status"] == expected_status

    def test_update_broadcast_history_status_missing_row(self):
        assert MessageBroadcastProcessor.update_broadcast_history_status(
            self._bot("test_history_missing_row"), "wamid.none", STATUSES.SUCCESS.value) == 0

    def test_late_failure_does_not_overwrite_success_on_send_log(self):
        bot = self._bot("test_late_failure_send_log")
        MessageBroadcastLogs(
            reference_id="ref_late", log_type="send", bot=bot, status=STATUSES.INITIATED.value,
            api_response={"messages": [{"id": "wamid.3"}]}, recipient="919000000000", errors=[],
        ).save()
        MessageBroadcastProcessor.mark_broadcast_log_success(bot, "wamid.3")
        MessageBroadcastProcessor.update_broadcast_log_errors(bot, "wamid.3", [{"code": 131049}])
        log = MessageBroadcastLogs.objects(bot=bot, reference_id="ref_late").get()
        assert log.status == STATUSES.SUCCESS.value
        assert not log.errors

    def test_failure_before_success_is_cleared_by_success(self):
        bot = self._bot("test_failure_then_success_send_log")
        MessageBroadcastLogs(
            reference_id="ref_fs", log_type="send", bot=bot, status=STATUSES.INITIATED.value,
            api_response={"messages": [{"id": "wamid.4"}]}, recipient="919000000000", errors=[],
        ).save()
        MessageBroadcastProcessor.update_broadcast_log_errors(bot, "wamid.4")
        log = MessageBroadcastLogs.objects(bot=bot, reference_id="ref_fs").get()
        assert log.status == STATUSES.FAIL.value
        assert log.errors == [{"title": "Message send failed", "message": "Delivery failed"}]
        MessageBroadcastProcessor.mark_broadcast_log_success(bot, "wamid.4")
        log.reload()
        assert log.status == STATUSES.SUCCESS.value
        assert not log.errors

    def test_extract_message_ids_includes_send_failures_without_message_id(self):
        MessageBroadcastLogs(
            reference_id=f"ref_extract_{self.run_id}", log_type="send", bot=self._bot("test_extract_failed"), status="Fail", retry_count=0,
            api_response={"error": "boom"}, recipient="919000000000",
            errors=[{"title": "Message send failed", "message": "boom"}],
        ).save()
        result = MessageBroadcastProcessor.extract_message_ids_from_broadcast_logs(f"ref_extract_{self.run_id}")
        assert len(result) == 1
        assert list(result.keys())[0].startswith("failed:")

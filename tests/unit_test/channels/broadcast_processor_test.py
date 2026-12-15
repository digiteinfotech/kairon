import os
from unittest.mock import patch, MagicMock

import mongomock
import pytest
from bson import ObjectId
from mongoengine import connect, ValidationError, DoesNotExist

from kairon.exceptions import AppException
from kairon.shared.chat.data_objects import ChannelLogs
from kairon.shared.constants import ChannelTypes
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

    @pytest.fixture
    def history(self):
        coll = mongomock.MongoClient().get_database("conv").get_collection("flattened_conversations")
        with patch.object(MessageBroadcastProcessor, "get_db_client", return_value=coll):
            yield coll

    @staticmethod
    def _send_log(bot, ref, recipient, api_response, **extra):
        return MessageBroadcastLogs(
            reference_id=ref, log_type="send", bot=bot, api_response=api_response, recipient=recipient,
            template_name="tmpl", template_params=[{"type": "body"}], template=[{"type": "BODY"}],
            status="Success", retry_count=0, **extra).save()

    @staticmethod
    def _channel_log(bot, wamid, status, errors=None):
        ChannelLogs(type=ChannelTypes.WHATSAPP.value, status=status, message_id=wamid, bot=bot,
                    user="919000000000", errors=errors or []).save()

    @staticmethod
    def _seed(history, bot, wamid, sender="919000000001", status=STATUSES.INITIATED.value):
        MessageBroadcastProcessor.log_broadcast_in_conversation_history(
            "tmpl", sender, [], [], status, history, bot, message_id=wamid, reference_id="ref")

    def test_history_created_initiated_for_each_recipient_without_webhook(self, history):
        bot, ref = "bh_create", "ref_create"
        self._send_log(bot, ref, "919000000001", {"messages": [{"id": "wamid.A1"}]})
        self._send_log(bot, ref, "919000000002", {"messages": [{"id": "wamid.A2"}]})
        MessageBroadcastProcessor.insert_status_received_on_channel_webhook(ref, "camp", 0)
        docs = {d["message_id"]: d for d in history.find({"bot": bot})}
        assert set(docs) == {"wamid.A1", "wamid.A2"}
        assert docs["wamid.A1"]["sender_id"] == "919000000001"
        assert docs["wamid.A2"]["sender_id"] == "919000000002"
        for d in docs.values():
            assert d["type"] == "broadcast"
            assert d["status"] == STATUSES.INITIATED.value
            assert d["reference_id"] == ref
            assert d["data"] == {"name": "tmpl", "template": [{"type": "BODY"}],
                                 "template_params": [{"type": "body"}]}

    def test_reconcile_twice_does_not_duplicate_or_reset_status(self, history):
        bot, ref = "bh_dup", "ref_dup"
        self._send_log(bot, ref, "919000000001", {"messages": [{"id": "wamid.B1"}]})
        MessageBroadcastProcessor.insert_status_received_on_channel_webhook(ref, "camp", 0)
        history.update_one({"message_id": "wamid.B1"}, {"$set": {"status": STATUSES.SUCCESS.value}})
        MessageBroadcastProcessor.insert_status_received_on_channel_webhook(ref, "camp", 0)
        docs = list(history.find({"bot": bot}))
        assert len(docs) == 1
        assert docs[0]["status"] == STATUSES.SUCCESS.value

    def test_sent_and_delivered_only_keep_initiated(self, history):
        bot, ref = "bh_sd", "ref_sd"
        self._send_log(bot, ref, "919000000001", {"messages": [{"id": "wamid.D1"}]})
        self._channel_log(bot, "wamid.D1", "sent")
        self._channel_log(bot, "wamid.D1", "delivered")
        MessageBroadcastProcessor.insert_status_received_on_channel_webhook(ref, "camp", 0)
        assert history.find_one({"bot": bot})["status"] == STATUSES.INITIATED.value

    def test_read_already_received_sets_success_without_duplicates(self, history):
        bot, ref = "bh_read", "ref_read"
        self._send_log(bot, ref, "919000000001", {"messages": [{"id": "wamid.R1"}]})
        for s in ("sent", "delivered", "read", "read"):
            self._channel_log(bot, "wamid.R1", s)
        MessageBroadcastProcessor.insert_status_received_on_channel_webhook(ref, "camp", 0)
        docs = list(history.find({"bot": bot}))
        assert len(docs) == 1
        assert docs[0]["status"] == STATUSES.SUCCESS.value

    def test_failed_without_read_sets_failed(self, history):
        bot, ref = "bh_fail", "ref_fail"
        self._send_log(bot, ref, "919000000001", {"messages": [{"id": "wamid.F1"}]})
        self._channel_log(bot, "wamid.F1", "failed",
                          errors=[{"code": 130472, "title": "t", "message": "m"}])
        MessageBroadcastProcessor.insert_status_received_on_channel_webhook(ref, "camp", 0)
        assert history.find_one({"bot": bot})["status"] == STATUSES.FAIL.value

    def test_read_wins_over_failed_out_of_order(self, history):
        bot, ref = "bh_ooo", "ref_ooo"
        self._send_log(bot, ref, "919000000001", {"messages": [{"id": "wamid.O1"}]})
        self._channel_log(bot, "wamid.O1", "failed", errors=[{"code": 1, "title": "t", "message": "m"}])
        self._channel_log(bot, "wamid.O1", "read")
        MessageBroadcastProcessor.insert_status_received_on_channel_webhook(ref, "camp", 0)
        assert history.find_one({"bot": bot})["status"] == STATUSES.SUCCESS.value

    def test_multiple_recipients_updated_independently(self, history):
        bot, ref = "bh_multi", "ref_multi"
        self._send_log(bot, ref, "919000000001", {"messages": [{"id": "wamid.M1"}]})
        self._send_log(bot, ref, "919000000002", {"messages": [{"id": "wamid.M2"}]})
        self._send_log(bot, ref, "919000000003", {"messages": [{"id": "wamid.M3"}]})
        self._channel_log(bot, "wamid.M1", "read")
        self._channel_log(bot, "wamid.M2", "failed", errors=[{"code": 1, "title": "t", "message": "m"}])
        MessageBroadcastProcessor.insert_status_received_on_channel_webhook(ref, "camp", 0)
        by_id = {d["message_id"]: d["status"] for d in history.find({"bot": bot})}
        assert by_id == {"wamid.M1": STATUSES.SUCCESS.value, "wamid.M2": STATUSES.FAIL.value,
                         "wamid.M3": STATUSES.INITIATED.value}

    def test_send_failure_without_wamid_creates_failed_history(self, history):
        bot, ref = "bh_nowamid", "ref_nowamid"
        log = self._send_log(bot, ref, "919000000009", {"error": {"code": 131026, "message": "boom"}},
                             errors=[{"code": 131026, "title": "t", "message": "boom"}])
        MessageBroadcastProcessor.insert_status_received_on_channel_webhook(ref, "camp", 0)
        docs = list(history.find({"bot": bot}))
        assert len(docs) == 1
        assert docs[0]["message_id"] == f"failed:{log.id}"
        assert docs[0]["status"] == STATUSES.FAIL.value

    def test_update_moves_initiated_to_success_once(self, history):
        self._seed(history, "bh_up", "wamid.U1")
        assert MessageBroadcastProcessor.update_broadcast_history_status("bh_up", "wamid.U1", STATUSES.SUCCESS.value) == 1
        assert MessageBroadcastProcessor.update_broadcast_history_status("bh_up", "wamid.U1", STATUSES.SUCCESS.value) == 0
        assert history.count_documents({"bot": "bh_up"}) == 1

    def test_late_failed_does_not_overwrite_success(self, history):
        self._seed(history, "bh_late", "wamid.L1")
        MessageBroadcastProcessor.update_broadcast_history_status("bh_late", "wamid.L1", STATUSES.SUCCESS.value)
        assert MessageBroadcastProcessor.update_broadcast_history_status("bh_late", "wamid.L1", STATUSES.FAIL.value) == 0
        assert history.find_one({"bot": "bh_late"})["status"] == STATUSES.SUCCESS.value

    def test_update_before_history_exists_does_not_upsert(self, history):
        assert MessageBroadcastProcessor.update_broadcast_history_status("bh_pre", "wamid.P1", STATUSES.SUCCESS.value) == 0
        assert history.count_documents({}) == 0

    def test_update_ignores_other_bot_and_non_broadcast_rows(self, history):
        self._seed(history, "bh_botA", "wamid.X1")
        history.insert_one({"bot": "bh_botA", "type": "flattened", "message_id": "wamid.X2",
                            "status": STATUSES.INITIATED.value})
        assert MessageBroadcastProcessor.update_broadcast_history_status("bh_botB", "wamid.X1", STATUSES.SUCCESS.value) == 0
        assert MessageBroadcastProcessor.update_broadcast_history_status("bh_botA", "wamid.X2", STATUSES.SUCCESS.value) == 0
        assert history.find_one({"message_id": "wamid.X1"})["status"] == STATUSES.INITIATED.value
        assert history.find_one({"message_id": "wamid.X2"})["status"] == STATUSES.INITIATED.value

    def test_update_is_per_recipient(self, history):
        self._seed(history, "bh_per", "wamid.Q1", sender="919000000001")
        self._seed(history, "bh_per", "wamid.Q2", sender="919000000002")
        MessageBroadcastProcessor.update_broadcast_history_status("bh_per", "wamid.Q1", STATUSES.SUCCESS.value)
        assert history.find_one({"message_id": "wamid.Q1"})["status"] == STATUSES.SUCCESS.value
        assert history.find_one({"message_id": "wamid.Q2"})["status"] == STATUSES.INITIATED.value

    def test_read_corrects_failed_history(self, history):
        self._seed(history, "bh_fix", "wamid.F1")
        assert MessageBroadcastProcessor.update_broadcast_history_status("bh_fix", "wamid.F1", STATUSES.FAIL.value) == 1
        assert MessageBroadcastProcessor.update_broadcast_history_status("bh_fix", "wamid.F1",
                                                                         STATUSES.SUCCESS.value) == 1
        assert history.find_one({"bot": "bh_fix"})["status"] == STATUSES.SUCCESS.value

    def test_late_failed_webhook_updates_send_log_errors(self, history):
        bot, ref = "bh_late_err", "ref_late_err"
        self._send_log(bot, ref, "919000000001", {"messages": [{"id": "wamid.E1"}]})
        errs = [{"code": 131000, "title": "x"}]
        MessageBroadcastProcessor.update_broadcast_log_errors(bot, "wamid.E1", errs)
        logs = MessageBroadcastProcessor.extract_message_ids_from_broadcast_logs(ref, 0)
        assert logs["wamid.E1"].errors == errs


    def test_log_errors_matches_message_id_shape(self, history):
        bot, ref = "bh_mid", "ref_mid"
        self._send_log(bot, ref, "919000000001", {"messageId": "gs-1"})
        errs = [{"code": 131000, "title": "x"}]
        MessageBroadcastProcessor.update_broadcast_log_errors(bot, "gs-1", errs)
        logs = MessageBroadcastProcessor.extract_message_ids_from_broadcast_logs(ref, 0)
        assert logs["gs-1"].errors == errs


    def test_log_errors_ignores_other_bot_and_unknown_id(self, history):
        bot, ref = "bh_iso", "ref_iso"
        self._send_log(bot, ref, "919000000001", {"messages": [{"id": "wamid.I1"}]})
        MessageBroadcastProcessor.update_broadcast_log_errors("other_bot", "wamid.I1", [{"code": 1}])
        MessageBroadcastProcessor.update_broadcast_log_errors(bot, "wamid.unknown", [{"code": 1}])
        logs = MessageBroadcastProcessor.extract_message_ids_from_broadcast_logs(ref, 0)
        assert not getattr(logs["wamid.I1"], "errors", None)


    def test_failed_twice_is_noop(self, history):
        self._seed(history, "bh_ff", "wamid.FF1")
        assert MessageBroadcastProcessor.update_broadcast_history_status("bh_ff", "wamid.FF1", STATUSES.FAIL.value) == 1
        assert MessageBroadcastProcessor.update_broadcast_history_status("bh_ff", "wamid.FF1", STATUSES.FAIL.value) == 0

    def test_late_failed_webhook_makes_recipient_eligible_for_resend(self, history):
        from kairon.shared.chat.processor import ChatDataProcessor
        bot, ref = "bh_e2e", "ref_e2e"
        self._seed(history, bot, "wamid.R1")
        self._send_log(bot, ref, "919000000001", {"messages": [{"id": "wamid.R1"}]})

        with patch("kairon.shared.chat.processor.ChannelLogs"):
            ChatDataProcessor.save_whatsapp_audit_log(
                {"id": "wamid.R1", "status": "failed", "errors": [{"code": 131000, "title": "x"}]},
                bot, "9190001", "919000000001", "whatsapp")

        logs = MessageBroadcastProcessor.extract_message_ids_from_broadcast_logs(ref, 0)
        eligible = [l for l in logs.values() if getattr(l, "errors", None)]
        assert len(eligible) == 1 and eligible[0].errors[0]["code"] == 131000
        assert history.find_one({"bot": bot})["status"] == STATUSES.FAIL.value

    def test_bare_failed_webhook_survives_reconcile(self, history):
        from kairon.shared.chat.processor import ChatDataProcessor
        bot, ref = "bh_bare", "ref_bare"
        self._seed(history, bot, "wamid.B1")
        self._send_log(bot, ref, "919000000001", {"messages": [{"id": "wamid.B1"}]})
        ChatDataProcessor.save_whatsapp_audit_log(
            {"id": "wamid.B1", "status": "failed"}, bot, "9190001", "919000000001",
            ChannelTypes.WHATSAPP.value)
        MessageBroadcastProcessor.insert_status_received_on_channel_webhook(ref, "camp", 0)
        logs = MessageBroadcastProcessor.extract_message_ids_from_broadcast_logs(ref, 0)
        assert logs["wamid.B1"].errors[0]["code"] == 131026
        assert history.find_one({"bot": bot})["status"] == STATUSES.FAIL.value

    def test_get_campaign_info_send_and_resend(self, history):
        self._send_log("bh_ci", "ref_ci", "919000000001", {"messages": [{"id": "wamid.CI1"}]})
        MessageBroadcastLogs(reference_id="ref_ci", log_type="resend", bot="bh_ci", retry_count=2,
                             api_response={"messageId": "gs-CI2"}, recipient="919000000001").save()
        assert MessageBroadcastProcessor.get_campaign_info("bh_ci", "wamid.CI1") == ("ref_ci", 0)
        assert MessageBroadcastProcessor.get_campaign_info("bh_ci", "gs-CI2") == ("ref_ci", 2)
        assert MessageBroadcastProcessor.get_campaign_info("other_bot", "wamid.CI1") == (None, None)
        assert MessageBroadcastProcessor.get_campaign_info("bh_ci", "unknown") == (None, None)

    def test_late_failed_webhook_tagged_with_campaign_and_retry_count(self, history):
        from kairon.shared.chat.processor import ChatDataProcessor
        MessageBroadcastLogs(reference_id="ref_tag", log_type="resend", bot="bh_tag", retry_count=1,
                             api_response={"messages": [{"id": "wamid.TG1"}]},
                             recipient="919000000001").save()
        ChatDataProcessor.save_whatsapp_audit_log(
            {"id": "wamid.TG1", "status": "failed", "errors": [{"code": 131000}]},
            "bh_tag", "9190001", "919000000001", ChannelTypes.WHATSAPP.value)
        row = ChannelLogs.objects(message_id="wamid.TG1").first()
        assert row.campaign_id == "ref_tag" and row.retry_count == 1


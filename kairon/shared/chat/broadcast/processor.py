import ujson as json
from datetime import datetime
from typing import Text, Dict, List

from loguru import logger
from mongoengine import DoesNotExist, Document

from kairon import Utility
from kairon.exceptions import AppException
from kairon.shared.chat.broadcast.constants import MessageBroadcastLogType
from kairon.shared.chat.broadcast.data_objects import MessageBroadcastSettings, SchedulerConfiguration, \
    RecipientsConfiguration, TemplateConfiguration, MessageBroadcastLogs
from kairon.shared.chat.data_objects import Channels, ChannelLogs
from kairon.shared.constants import ChannelTypes, FLATTENED_CONVERSATIONS
from kairon.shared.data.constant import EVENT_STATUS, STATUSES
from kairon.shared.data.data_objects import BotSettings


class MessageBroadcastProcessor:

    @staticmethod
    def get_settings(notification_id: Text, bot: Text, **kwargs):
        try:
            settings = MessageBroadcastSettings.objects(id=notification_id, bot=bot).get()
            settings = settings.to_mongo().to_dict()
            settings["_id"] = settings["_id"].__str__()
            return settings
        except DoesNotExist:
            raise AppException("Notification settings not found!")

    @staticmethod
    def list_settings(bot: Text, **kwargs):
        kwargs['bot'] = bot
        kwargs["status"] = kwargs.get("status", True)
        for settings in MessageBroadcastSettings.objects(**kwargs):
            settings = settings.to_mongo().to_dict()
            settings['_id'] = settings['_id'].__str__()
            yield settings

    @staticmethod
    def _get_max_template_limit(bot: Text) -> int:
        bot_settings = BotSettings.objects(bot=bot).first()
        return bot_settings.max_template_per_broadcast if bot_settings else 5

    @staticmethod
    def add_scheduled_task(bot: Text, user: Text, config: Dict):
        channel = config.get("connector_type")
        Utility.is_exist(MessageBroadcastSettings, f"Schedule with name '{config['name']}' exists!", bot=bot,
                         name=config['name'], status=True)
        if not Utility.is_exist(Channels, raise_error=False, bot=bot, connector_type=channel):
            raise AppException(f"Channel '{channel}' not configured!")
        if channel == ChannelTypes.WHATSAPP.value and "bsp_type" not in config:
            channel_doc = Channels.objects(bot=bot, connector_type=channel).first()
            if channel_doc and channel_doc.config.get("bsp_type"):
                config["bsp_type"] = channel_doc.config["bsp_type"]
        max_template_limit = MessageBroadcastProcessor._get_max_template_limit(bot)
        template_config = config.get("template_config") or []
        if len(template_config) > max_template_limit:
            raise AppException(f"Max template limit per broadcast is {max_template_limit}!")
        config["bot"] = bot
        config["user"] = user
        return MessageBroadcastSettings(**config).save().id.__str__()

    @staticmethod
    def update_scheduled_task(notification_id: Text, bot: Text, user: Text, config: Dict):
        if not config.get("scheduler_config") :
            raise AppException("scheduler_config is required!")

        try:
            settings = MessageBroadcastSettings.objects(id=notification_id, bot=bot, status=True).get()
            settings.name = config["name"]
            settings.connector_type = config["connector_type"]
            settings.broadcast_type = config["broadcast_type"]

            scheduler_config = SchedulerConfiguration(**config["scheduler_config"])

            if scheduler_config.expression_type == "epoch":
                try:
                    epoch_time = int(scheduler_config.schedule)
                except ValueError:
                    raise AppException("schedule must be a valid integer epoch time for 'epoch' type")

                scheduler_config.schedule = epoch_time

            settings.scheduler_config = scheduler_config

            settings.recipients_config = RecipientsConfiguration(**config["recipients_config"]) if config.get("recipients_config") else None
            template_config = config.get("template_config") or []
            max_template_limit = MessageBroadcastProcessor._get_max_template_limit(bot)
            if len(template_config) > max_template_limit:
                raise AppException(f"Max template limit per broadcast is {max_template_limit}!")
            settings.template_config = [TemplateConfiguration(**template) for template in template_config]
            settings.pyscript = config.get("pyscript")
            settings.collection_config = config.get("collection_config", {})
            settings.user = user
            settings.timestamp = datetime.utcnow()
            settings.save()
        except DoesNotExist as e:
            logger.exception(e)
            raise AppException("Notification settings not found!")

    @staticmethod
    def delete_task(notification_id: Text, bot: Text, delete_permanently: bool = True):
        try:
            if delete_permanently:
                settings = MessageBroadcastSettings.objects(id=notification_id, bot=bot).get()
                settings.delete()
            else:
                settings = MessageBroadcastSettings.objects(id=notification_id, bot=bot).get()
                settings.status = False
                settings.save()
        except DoesNotExist:
            raise AppException("Notification settings not found!")

    @staticmethod
    def add_event_log(bot: Text, log_type: Text, reference_id: Text = None, status: Text = None, **kwargs):
        is_resend = kwargs.pop("is_resend", False)
        event_completion_states = [] if is_resend else [EVENT_STATUS.FAIL.value, EVENT_STATUS.COMPLETED.value]
        is_new_log = log_type in {MessageBroadcastLogType.send.value,
                                  MessageBroadcastLogType.resend.value,
                                  MessageBroadcastLogType.self.value} or kwargs.pop("is_new_log", None)
        try:
            if is_new_log and not is_resend:
                raise DoesNotExist()
            log = MessageBroadcastLogs.objects(bot=bot, reference_id=reference_id, log_type=log_type,
                                               status__nin=event_completion_states).get()
        except DoesNotExist:
            log = MessageBroadcastLogs(bot=bot, reference_id=reference_id, log_type=log_type)
        if status:
            log.status = status
        retry_count = kwargs.get("retry_count")
        force_update = f"retry_count_{retry_count}_status"
        for key, value in kwargs.items():
            if (force_update == key or not getattr(log, key, None)) and Utility.is_picklable_for_mongo({key: value}):
                setattr(log, key, value)
        log.save()

    @staticmethod
    def get_excluded_projection(bot: Text):
        max_template_limit = MessageBroadcastProcessor._get_max_template_limit(bot)
        projection = {
            "_id": 0,
            "recipients": 0,
            "contacts": 0,
            "messages_list": 0,
            "recipients_list": 0,
            "template_params": 0,
            "success_received": 0,
        }

        projection.update({
            f"template_params_{i}": 0
            for i in range(1, max_template_limit + 1)
        })

        return projection

    @staticmethod
    def get_broadcast_logs(bot: Text, start_idx: int = 0, page_size: int = 10, **kwargs):
        kwargs["bot"] = bot
        if "retry_count" in kwargs:
            kwargs["retry_count"] = int(kwargs["retry_count"])
        start_idx = int(start_idx)
        page_size = int(page_size)

        excluded_projection_keys = MessageBroadcastProcessor.get_excluded_projection(bot)

        query_objects = MessageBroadcastLogs.objects(**kwargs).order_by("-timestamp").skip(start_idx).limit(page_size).fields(**excluded_projection_keys)
        total_count = MessageBroadcastLogs.objects(**kwargs).count()
        logs = query_objects.to_json()
        logs = json.loads(logs)
        return logs, total_count

    @staticmethod
    def get_reference_id_from_broadcasting_logs(event_id):
        log = MessageBroadcastLogs.objects(
            event_id=event_id,
            log_type=MessageBroadcastLogType.common.value
        ).order_by('-timestamp').first()
        return log.reference_id

    @staticmethod
    def upsert_broadcast_progress_log(bot: str, reference_id: str, event_id: str, progress: int, total: int):
        try:
            log = MessageBroadcastLogs.objects(bot=bot, reference_id=reference_id, event_id=event_id,
                                               log_type=MessageBroadcastLogType.progress.value).get()
            setattr(log, 'progress', progress)
            setattr(log, 'total', total)
            log.save()

        except DoesNotExist:
            log = MessageBroadcastLogs(bot=bot, reference_id=reference_id, event_id=event_id,
                                       log_type=MessageBroadcastLogType.progress.value, progress=progress, total=total)
            log.save()


    @staticmethod
    def update_broadcast_logs_with_template(reference_id: Text, event_id: Text, raw_template: List[Dict],
                                            template_name: Text, log_type: MessageBroadcastLogType,
                                            retry_count: int = 0, **kwargs):
        message_broadcast_logs = MessageBroadcastLogs.objects(reference_id=reference_id,
                                                              template_name=template_name,
                                                              event_id=event_id,
                                                              log_type=log_type,
                                                              retry_count=retry_count)
        message_broadcast_logs.update(template=raw_template, **kwargs)

    @staticmethod
    def extract_message_ids_from_broadcast_logs(reference_id: Text, retry_count: int = 0):
        log_type = MessageBroadcastLogType.resend.value if retry_count > 0 else MessageBroadcastLogType.send.value
        message_broadcast_logs = MessageBroadcastLogs.objects(reference_id=reference_id,
                                                              log_type=log_type,
                                                              retry_count=retry_count)

        broadcast_logs = {}
        for log in message_broadcast_logs:
            if not log.api_response:
                continue
            messages = log.api_response.get('messages', [])
            if messages:
                for message in messages:
                    if message.get('id'):
                        broadcast_logs[message['id']] = log
            elif log.api_response.get('messageId'):
                broadcast_logs[log.api_response['messageId']] = log
            elif getattr(log, "errors", None) or log.api_response.get("error"):
                broadcast_logs[f"failed:{log.id}"] = log
        return broadcast_logs

    @staticmethod
    def get_db_client(bot: Text):
        import pymongo

        config = Utility.get_local_db()
        client = pymongo.MongoClient(
            host=config['host'], username=config.get('username'), password=config.get('password'),
            authSource=config['options'].get("authSource") if config['options'].get("authSource") else "admin"
        )
        db = client.get_database(config['db'])
        coll = db.get_collection(bot)
        return coll

    @staticmethod
    def log_broadcast_in_conversation_history(template_id, contact: Text, template_params, template,
                                              status, mongo_client, bot, message_id, reference_id):
        import time
        from uuid6 import uuid7

        mongo_client.update_one(
            {"bot": bot, "type": "broadcast", "message_id": message_id},
            {"$setOnInsert": {
                "type": "broadcast", "sender_id": contact, "conversation_id": uuid7().hex, "timestamp": time.time(),
                "data": {"name": template_id, "template": template, "template_params": template_params},
                "bot": bot, "status": status, "message_id": message_id, "reference_id": reference_id
            }},
            upsert=True,
        )

    @staticmethod
    def update_broadcast_history_status(bot: Text, message_id: Text, status: Text, mongo_client=None):
        allowed_current = ([STATUSES.INITIATED.value, STATUSES.FAIL.value]
                           if status == STATUSES.SUCCESS.value
                           else [STATUSES.INITIATED.value])
        try:
            client = mongo_client if mongo_client is not None \
                else MessageBroadcastProcessor.get_db_client(FLATTENED_CONVERSATIONS)
            result = client.update_one(
                {"bot": bot, "type": "broadcast", "message_id": message_id, "status": {"$in": allowed_current}},
                {"$set": {"status": status}})
            return result.modified_count
        except Exception as e:
            logger.exception(e)
            return 0

    @staticmethod
    def __add_broadcast_logs_status_and_errors(reference_id: Text, campaign_name: Text,
                                               broadcast_logs: Dict[Text, Document], retry_count: int = 0):
        message_ids = list(broadcast_logs.keys())
        client = MessageBroadcastProcessor.get_db_client(FLATTENED_CONVERSATIONS)

        for msg_id, broadcast_log in broadcast_logs.items():
            send_failed = msg_id.startswith("failed:") or bool(getattr(broadcast_log, "errors", None))
            MessageBroadcastProcessor.log_broadcast_in_conversation_history(
                template_id=broadcast_log['template_name'], contact=broadcast_log['recipient'],
                template_params=broadcast_log['template_params'],
                template=getattr(broadcast_log, "template", None),
                status=STATUSES.FAIL.value if send_failed else STATUSES.INITIATED.value,
                mongo_client=client, bot=broadcast_log['bot'],
                message_id=msg_id, reference_id=reference_id,
            )

        channel_logs = ChannelLogs.objects(message_id__in=message_ids, type=ChannelTypes.WHATSAPP.value).order_by("timestamp")
        logged_msg_ids = []
        for log in channel_logs:
            msg_id = log["message_id"]
            bot = broadcast_logs[msg_id]['bot']
            outcome = MessageBroadcastProcessor.get_history_status_for_webhook(log["status"], log["errors"])
            if not outcome or (msg_id, outcome) in logged_msg_ids:
                continue
            logged_msg_ids.append((msg_id, outcome))
            if outcome == STATUSES.SUCCESS.value:
                MessageBroadcastProcessor.mark_broadcast_log_success(bot, msg_id)
            else:
                MessageBroadcastProcessor.update_broadcast_log_errors(bot, msg_id, list(log["errors"]))
            MessageBroadcastProcessor.update_broadcast_history_status(bot, msg_id, outcome, mongo_client=client)

        ChannelLogs.objects(message_id__in=message_ids, type=ChannelTypes.WHATSAPP.value).update(
            campaign_id=reference_id, campaign_name=campaign_name, retry_count=retry_count
        )

    @staticmethod
    def update_retry_count(notification_id: Text, bot: Text, user: Text, retry_count: int = 0):
        try:
            settings = MessageBroadcastSettings.objects(id=notification_id, bot=bot).get()
            settings.retry_count = retry_count
            settings.user = user
            settings.timestamp = datetime.utcnow()
            settings.save()
            return settings.to_mongo().to_dict()
        except DoesNotExist as e:
            logger.exception(e)
            raise AppException("Notification settings not found!")

    @staticmethod
    def insert_status_received_on_channel_webhook(reference_id: Text, broadcast_name: Text, retry_count: int = 0):
        broadcast_logs = MessageBroadcastProcessor.extract_message_ids_from_broadcast_logs(reference_id,
                                                                                           retry_count)
        if broadcast_logs:
            MessageBroadcastProcessor.__add_broadcast_logs_status_and_errors(reference_id, broadcast_name,
                                                                             broadcast_logs, retry_count)

    @staticmethod
    def get_channel_metrics(channel_type: Text, bot: Text):
        result = list(ChannelLogs.objects.aggregate([
            {'$match': {'bot': bot, 'type': channel_type}},
            {'$group': {
                '_id': {
                    'campaign_id': '$campaign_id',
                    'status': '$status',
                    'retry_count': {'$ifNull': ['$retry_count', 0]}
                },
                'count': {'$sum': 1}
            }},
            {'$group': {
                '_id': {
                    'campaign_id': '$_id.campaign_id',
                    'retry_count': '$_id.retry_count'
                },
                'statuses': {
                    '$push': {
                        'k': '$_id.status',
                        'v': '$count'
                    }
                }
            }},
            {'$group': {
                '_id': '$_id.campaign_id',
                'campaign_metrics': {
                    '$push': {
                        'retry_count': '$_id.retry_count',
                        'statuses': {
                            '$arrayToObject': '$statuses'
                        }
                    }
                }
            }},
            {'$project': {
                '_id': 0,
                'campaign_id': '$_id',
                'campaign_metrics': 1
            }}
        ]))

        return result

    @staticmethod
    def get_campaign_id(message_id: Text, bot: Text):
        campaign_id = None
        try:
            log = MessageBroadcastLogs.objects(bot=bot, api_response__messages__id=message_id, log_type=MessageBroadcastLogType.send.value)
            if not log:
                log = MessageBroadcastLogs.objects(bot=bot, api_response__messageId=message_id, log_type=MessageBroadcastLogType.send.value)
            if log:
                campaign_id = log[0].reference_id
        except Exception as e:
            logger.debug(e)

        return campaign_id

    @staticmethod
    def fetch_media_ids(bot: Text, user: Text):
        from kairon.shared.constants import WhatsappBSPTypes
        from kairon.shared.chat.processor import ChatDataProcessor
        from kairon.shared.channels.whatsapp.bsp.factory import BusinessServiceProviderFactory
        channel_config = ChatDataProcessor.get_channel_config(ChannelTypes.WHATSAPP.value, bot, mask_characters=False)
        bsp_type = channel_config.get("config", {}).get("bsp_type", WhatsappBSPTypes.bsp_360dialog.value)
        bsp_class = BusinessServiceProviderFactory.get_instance(bsp_type)(bot, user)
        return bsp_class.fetch_media_ids(bot)

    @staticmethod
    def fetch_broadcast_media_ids(bot: Text, user: Text):
        from kairon.shared.constants import WhatsappBSPTypes
        from kairon.shared.chat.processor import ChatDataProcessor
        from kairon.shared.channels.whatsapp.bsp.factory import BusinessServiceProviderFactory
        channel_config = ChatDataProcessor.get_channel_config(ChannelTypes.WHATSAPP.value, bot, mask_characters=False)
        bsp_type = channel_config.get("config", {}).get("bsp_type", WhatsappBSPTypes.bsp_360dialog.value)
        bsp_class = BusinessServiceProviderFactory.get_instance(bsp_type)(bot, user)
        return bsp_class.fetch_broadcast_media_ids(bot)

    @staticmethod
    def get_history_status_for_webhook(status: Text, errors: list = None):
        if errors or status == "failed":
            return STATUSES.FAIL.value
        if status:
            return STATUSES.SUCCESS.value
        return None

    @staticmethod
    def update_broadcast_log_errors(bot: Text, message_id: Text, errors: list = None):
        errors = errors or [{"title": "Message send failed", "message": "Delivery failed"}]
        try:
            MessageBroadcastLogs.objects(__raw__={
                "bot": bot,
                "log_type": {"$in": [MessageBroadcastLogType.send.value, MessageBroadcastLogType.resend.value]},
                "$or": [
                    {"api_response.messages.id": message_id},
                    {"api_response.messageId": message_id},
                ],
                "success_received": {"$ne": True},
            }).update(__raw__={"$set": {"errors": errors, "status": STATUSES.FAIL.value}})
        except Exception as e:
            logger.exception(e)

    @staticmethod
    def mark_broadcast_log_success(bot: Text, message_id: Text):
        try:
            MessageBroadcastLogs.objects(__raw__={
                "bot": bot,
                "log_type": {"$in": [MessageBroadcastLogType.send.value, MessageBroadcastLogType.resend.value]},
                "$or": [
                    {"api_response.messages.id": message_id},
                    {"api_response.messageId": message_id},
                ],
            }).update(__raw__={"$set": {"success_received": True, "errors": [], "status": STATUSES.SUCCESS.value}})
        except Exception as e:
            logger.exception(e)


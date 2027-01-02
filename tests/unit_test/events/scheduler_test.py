import os
import re
import threading
import time
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
import pytz
from apscheduler.events import JobExecutionEvent, EVENT_JOB_ERROR, EVENT_JOB_MISSED, EVENT_JOB_EXECUTED
from apscheduler.jobstores.base import JobLookupError
from apscheduler.jobstores.mongodb import MongoDBJobStore
from bson import ObjectId
from pymongo.results import UpdateResult, DeleteResult
from kairon.exceptions import AppException
from kairon.shared.constants import EventClass
from kairon.shared.data.constant import TASK_TYPE
from kairon.shared.utils import Utility

os.environ["system_file"] = "./tests/testing_data/system.yaml"


class TestMessageBroadcastProcessor:

    @patch("apscheduler.schedulers.background.BackgroundScheduler.start", autospec=True)
    def test_scheduler_attributes(self, mock_scheduler):
        from kairon.events.scheduler.kscheduler import KScheduler

        bot = "test_bot"
        user = "test_user"
        scheduler = KScheduler()
        assert scheduler.name == "KScheduler"
        assert scheduler._KScheduler__scheduler._job_defaults == {'misfire_grace_time': 7200, 'coalesce': True,
                                                                  'max_instances': 1}
        scheduler_type = Utility.environment["events"]["scheduler"]["type"]
        mongostore = scheduler._KScheduler__scheduler._jobstores[scheduler_type]
        assert isinstance(mongostore, MongoDBJobStore)
        assert mongostore.collection.full_name == f'{Utility.environment["events"]["queue"]["name"]}.' \
                                                  f'{Utility.environment["events"]["scheduler"]["collection"]}'

    @patch("pymongo.collection.Collection.create_index")
    @patch("apscheduler.schedulers.background.BackgroundScheduler.start", autospec=True)
    @patch("apscheduler.schedulers.base.BaseScheduler.add_job", autospec=True)
    def test_add_schedule(self, mock_add_job, mock_scheduler, mock_collection):
        from kairon.events.scheduler.kscheduler import KScheduler

        bot = "test_bot"
        user = "test_user"
        event_id = ObjectId().__str__()
        cron_exp = "21 11 1 4 1"
        body = {"bot": bot, "user": user, "event_id": event_id}
        scheduler = KScheduler()

        with patch.dict(Utility.environment["events"]["executor"], {"type": "aws_lambda"}):
            scheduler.add_job(event_id, TASK_TYPE.EVENT.value, cron_exp,
                              EventClass.message_broadcast.value, body, "Asia/Kolkata")

            args, kwargs = mock_add_job.call_args
            assert kwargs['id']
            assert kwargs['name'] == 'execute_task'
            assert kwargs['jobstore'] == 'kscheduler'

            assert args[1].__name__ == 'execute_task'
            assert args[1].__self__.__class__.__name__ == 'LambdaExecutor'
            assert args[2]

            assert args[3][0] == 'message_broadcast'
            assert args[3][1] == {'bot': 'test_bot', 'user': 'test_user', 'event_id': event_id}

    @patch("apscheduler.schedulers.background.BackgroundScheduler.get_jobs", autospec=True)
    @patch("apscheduler.schedulers.background.BackgroundScheduler.start", autospec=True)
    def test_list_jobs(self, mock_start, mock_get_jobs):
        from kairon.events.scheduler.kscheduler import KScheduler

        pickled_jobs = yield [{'id': '6425c8a78bfce37a0bc6a962',
                         'job_state': b'\x80\x05\x95\xbf\x04\x00\x00\x00\x00\x00\x00}\x94(\x8c\x07version\x94K\x01\x8c\x02id\x94\x8c\x186425c8a78bfce37a0bc6a962\x94\x8c\x04func\x94\x8c9kairon.events.executors.lamda:LambdaExecutor.execute_task\x94\x8c\x07trigger\x94\x8c\x19apscheduler.triggers.cron\x94\x8c\x0bCronTrigger\x94\x93\x94)\x81\x94}\x94(h\x01K\x02\x8c\x08timezone\x94\x8c\x04pytz\x94\x8c\x02_p\x94\x93\x94(\x8c\x0cAsia/Kolkata\x94M\xbcRK\x00\x8c\x03LMT\x94t\x94R\x94\x8c\nstart_date\x94N\x8c\x08end_date\x94N\x8c\x06fields\x94]\x94(\x8c apscheduler.triggers.cron.fields\x94\x8c\tBaseField\x94\x93\x94)\x81\x94}\x94(\x8c\x04name\x94\x8c\x04year\x94\x8c\nis_default\x94\x88\x8c\x0bexpressions\x94]\x94\x8c%apscheduler.triggers.cron.expressions\x94\x8c\rAllExpression\x94\x93\x94)\x81\x94}\x94\x8c\x04step\x94Nsbaubh\x18\x8c\nMonthField\x94\x93\x94)\x81\x94}\x94(h\x1d\x8c\x05month\x94h\x1f\x89h ]\x94h"\x8c\x0fRangeExpression\x94\x93\x94)\x81\x94}\x94(h\'N\x8c\x05first\x94K\x04\x8c\x04last\x94K\x04ubaubh\x18\x8c\x0fDayOfMonthField\x94\x93\x94)\x81\x94}\x94(h\x1d\x8c\x03day\x94h\x1f\x89h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x01h3K\x01ubaubh\x18\x8c\tWeekField\x94\x93\x94)\x81\x94}\x94(h\x1d\x8c\x04week\x94h\x1f\x88h ]\x94h$)\x81\x94}\x94h\'Nsbaubh\x18\x8c\x0eDayOfWeekField\x94\x93\x94)\x81\x94}\x94(h\x1d\x8c\x0bday_of_week\x94h\x1f\x89h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x01h3K\x01ubaubh\x1a)\x81\x94}\x94(h\x1d\x8c\x04hour\x94h\x1f\x89h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x0bh3K\x0bubaubh\x1a)\x81\x94}\x94(h\x1d\x8c\x06minute\x94h\x1f\x89h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x15h3K\x15ubaubh\x1a)\x81\x94}\x94(h\x1d\x8c\x06second\x94h\x1f\x88h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x00h3K\x00ubaube\x8c\x06jitter\x94Nub\x8c\x08executor\x94\x8c\x07default\x94\x8c\x04args\x94\x8c\x1dkairon.events.executors.lamda\x94\x8c\x0eLambdaExecutor\x94\x93\x94)\x81\x94\x8c\x11message_broadcast\x94}\x94(\x8c\x03bot\x94\x8c\x08test_bot\x94\x8c\x04user\x94\x8c\ttest_user\x94\x8c\x08event_id\x94h\x03u\x87\x94\x8c\x06kwargs\x94}\x94h\x1d\x8c\x0cexecute_task\x94\x8c\x12misfire_grace_time\x94M \x1c\x8c\x08coalesce\x94\x88\x8c\rmax_instances\x94K\x01\x8c\rnext_run_time\x94\x8c\x08datetime\x94\x8c\x08datetime\x94\x93\x94C\n\x07\xe9\x04\x01\x0b\x15\x00\x00\x00\x00\x94h\x0f(h\x10MXMK\x00\x8c\x03IST\x94t\x94R\x94\x86\x94R\x94u.'},
                        {'id': '6425c9223603a1e5de0d218e',
                         'job_state': b'\x80\x05\x95\xbf\x04\x00\x00\x00\x00\x00\x00}\x94(\x8c\x07version\x94K\x01\x8c\x02id\x94\x8c\x186425c9223603a1e5de0d218e\x94\x8c\x04func\x94\x8c9kairon.events.executors.lamda:LambdaExecutor.execute_task\x94\x8c\x07trigger\x94\x8c\x19apscheduler.triggers.cron\x94\x8c\x0bCronTrigger\x94\x93\x94)\x81\x94}\x94(h\x01K\x02\x8c\x08timezone\x94\x8c\x04pytz\x94\x8c\x02_p\x94\x93\x94(\x8c\x0cAsia/Kolkata\x94M\xbcRK\x00\x8c\x03LMT\x94t\x94R\x94\x8c\nstart_date\x94N\x8c\x08end_date\x94N\x8c\x06fields\x94]\x94(\x8c apscheduler.triggers.cron.fields\x94\x8c\tBaseField\x94\x93\x94)\x81\x94}\x94(\x8c\x04name\x94\x8c\x04year\x94\x8c\nis_default\x94\x88\x8c\x0bexpressions\x94]\x94\x8c%apscheduler.triggers.cron.expressions\x94\x8c\rAllExpression\x94\x93\x94)\x81\x94}\x94\x8c\x04step\x94Nsbaubh\x18\x8c\nMonthField\x94\x93\x94)\x81\x94}\x94(h\x1d\x8c\x05month\x94h\x1f\x89h ]\x94h"\x8c\x0fRangeExpression\x94\x93\x94)\x81\x94}\x94(h\'N\x8c\x05first\x94K\x04\x8c\x04last\x94K\x04ubaubh\x18\x8c\x0fDayOfMonthField\x94\x93\x94)\x81\x94}\x94(h\x1d\x8c\x03day\x94h\x1f\x89h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x01h3K\x01ubaubh\x18\x8c\tWeekField\x94\x93\x94)\x81\x94}\x94(h\x1d\x8c\x04week\x94h\x1f\x88h ]\x94h$)\x81\x94}\x94h\'Nsbaubh\x18\x8c\x0eDayOfWeekField\x94\x93\x94)\x81\x94}\x94(h\x1d\x8c\x0bday_of_week\x94h\x1f\x89h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x01h3K\x01ubaubh\x1a)\x81\x94}\x94(h\x1d\x8c\x04hour\x94h\x1f\x89h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x0bh3K\x0bubaubh\x1a)\x81\x94}\x94(h\x1d\x8c\x06minute\x94h\x1f\x89h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x15h3K\x15ubaubh\x1a)\x81\x94}\x94(h\x1d\x8c\x06second\x94h\x1f\x88h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x00h3K\x00ubaube\x8c\x06jitter\x94Nub\x8c\x08executor\x94\x8c\x07default\x94\x8c\x04args\x94\x8c\x1dkairon.events.executors.lamda\x94\x8c\x0eLambdaExecutor\x94\x93\x94)\x81\x94\x8c\x11message_broadcast\x94}\x94(\x8c\x03bot\x94\x8c\x08test_bot\x94\x8c\x04user\x94\x8c\ttest_user\x94\x8c\x08event_id\x94h\x03u\x87\x94\x8c\x06kwargs\x94}\x94h\x1d\x8c\x0cexecute_task\x94\x8c\x12misfire_grace_time\x94M \x1c\x8c\x08coalesce\x94\x88\x8c\rmax_instances\x94K\x01\x8c\rnext_run_time\x94\x8c\x08datetime\x94\x8c\x08datetime\x94\x93\x94C\n\x07\xe9\x04\x01\x0b\x15\x00\x00\x00\x00\x94h\x0f(h\x10MXMK\x00\x8c\x03IST\x94t\x94R\x94\x86\x94R\x94u.'}, ]

        mock_get_jobs.return_value = pickled_jobs
        scheduler = KScheduler()
        assert scheduler.list_jobs() == ['6425c8a78bfce37a0bc6a962', '6425c9223603a1e5de0d218e']

        args, kwargs = mock_get_jobs.call_args
        assert kwargs['jobstore'] == "kscheduler"

    @patch("apscheduler.schedulers.background.BackgroundScheduler.get_job", autospec=True)
    @patch("apscheduler.schedulers.background.BackgroundScheduler.start", autospec=True)
    def test_get_job(self, mock_start, mock_find_job):
        from kairon.events.scheduler.kscheduler import KScheduler
        from apscheduler.job import Job
        import pickle

        scheduler = KScheduler()

        def __mock_mongo_get_job(*args, **kwargs):
            job_state = pickle.loads(b'\x80\x05\x95\xbf\x04\x00\x00\x00\x00\x00\x00}\x94(\x8c\x07version\x94K\x01\x8c\x02id\x94\x8c\x186425ca191eaaf86e3a7b5e3f\x94\x8c\x04func\x94\x8c9kairon.events.executors.lamda:LambdaExecutor.execute_task\x94\x8c\x07trigger\x94\x8c\x19apscheduler.triggers.cron\x94\x8c\x0bCronTrigger\x94\x93\x94)\x81\x94}\x94(h\x01K\x02\x8c\x08timezone\x94\x8c\x04pytz\x94\x8c\x02_p\x94\x93\x94(\x8c\x0cAsia/Kolkata\x94M\xbcRK\x00\x8c\x03LMT\x94t\x94R\x94\x8c\nstart_date\x94N\x8c\x08end_date\x94N\x8c\x06fields\x94]\x94(\x8c apscheduler.triggers.cron.fields\x94\x8c\tBaseField\x94\x93\x94)\x81\x94}\x94(\x8c\x04name\x94\x8c\x04year\x94\x8c\nis_default\x94\x88\x8c\x0bexpressions\x94]\x94\x8c%apscheduler.triggers.cron.expressions\x94\x8c\rAllExpression\x94\x93\x94)\x81\x94}\x94\x8c\x04step\x94Nsbaubh\x18\x8c\nMonthField\x94\x93\x94)\x81\x94}\x94(h\x1d\x8c\x05month\x94h\x1f\x89h ]\x94h"\x8c\x0fRangeExpression\x94\x93\x94)\x81\x94}\x94(h\'N\x8c\x05first\x94K\x04\x8c\x04last\x94K\x04ubaubh\x18\x8c\x0fDayOfMonthField\x94\x93\x94)\x81\x94}\x94(h\x1d\x8c\x03day\x94h\x1f\x89h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x01h3K\x01ubaubh\x18\x8c\tWeekField\x94\x93\x94)\x81\x94}\x94(h\x1d\x8c\x04week\x94h\x1f\x88h ]\x94h$)\x81\x94}\x94h\'Nsbaubh\x18\x8c\x0eDayOfWeekField\x94\x93\x94)\x81\x94}\x94(h\x1d\x8c\x0bday_of_week\x94h\x1f\x89h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x01h3K\x01ubaubh\x1a)\x81\x94}\x94(h\x1d\x8c\x04hour\x94h\x1f\x89h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x0bh3K\x0bubaubh\x1a)\x81\x94}\x94(h\x1d\x8c\x06minute\x94h\x1f\x89h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x15h3K\x15ubaubh\x1a)\x81\x94}\x94(h\x1d\x8c\x06second\x94h\x1f\x88h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x00h3K\x00ubaube\x8c\x06jitter\x94Nub\x8c\x08executor\x94\x8c\x07default\x94\x8c\x04args\x94\x8c\x1dkairon.events.executors.lamda\x94\x8c\x0eLambdaExecutor\x94\x93\x94)\x81\x94\x8c\x11message_broadcast\x94}\x94(\x8c\x03bot\x94\x8c\x08test_bot\x94\x8c\x04user\x94\x8c\ttest_user\x94\x8c\x08event_id\x94h\x03u\x87\x94\x8c\x06kwargs\x94}\x94h\x1d\x8c\x0cexecute_task\x94\x8c\x12misfire_grace_time\x94M \x1c\x8c\x08coalesce\x94\x88\x8c\rmax_instances\x94K\x01\x8c\rnext_run_time\x94\x8c\x08datetime\x94\x8c\x08datetime\x94\x93\x94C\n\x07\xe9\x04\x01\x0b\x15\x00\x00\x00\x00\x94h\x0f(h\x10MXMK\x00\x8c\x03IST\x94t\x94R\x94\x86\x94R\x94u.')
            job = Job.__new__(Job)
            job.__setstate__(job_state)
            return job

        mock_find_job.return_value = __mock_mongo_get_job()
        event_id = '6425ca191eaaf86e3a7b5e3f'
        job_info = scheduler.get_job(event_id)

        args, kwargs = mock_find_job.call_args
        assert args[1] == event_id
        assert kwargs['jobstore'] == 'kscheduler'

        assert job_info.args[2] == {'bot': 'test_bot', 'user': 'test_user', 'event_id': '6425ca191eaaf86e3a7b5e3f'}
        assert job_info.coalesce
        assert job_info.func_ref == 'kairon.events.executors.lamda:LambdaExecutor.execute_task'
        assert job_info.id == '6425ca191eaaf86e3a7b5e3f'
        assert job_info.misfire_grace_time == 7200
        assert job_info.name == "execute_task"
        assert job_info.trigger

    @patch("pymongo.collection.Collection.find_one")
    def test_get_job_not_exists(self, mock_find_job):
        from kairon.events.scheduler.kscheduler import KScheduler

        bot = "test_bot"
        user = "test_user"
        scheduler = KScheduler()
        mock_find_job.return_value = None
        with pytest.raises(AppException, match="Job not found!"):
            scheduler.get_job(ObjectId().__str__())

    def test_add_schedule_executor_not_configured(self, monkeypatch):
        from kairon.events.scheduler.kscheduler import KScheduler

        bot = "test_bot"
        user = "test_user"
        event_id = ObjectId().__str__()
        cron_exp = "21 11 * * *"
        body = {"bot": bot, "user": user, "event_id": event_id}
        scheduler = KScheduler()
        monkeypatch.setitem(Utility.environment["events"]["executor"], "type", None)
        with pytest.raises(AppException, match=re.escape(
                "Executor type not configured in system.yaml. Valid types: ['aws_lambda', 'dramatiq', 'standalone', 'callback']")):
            scheduler.add_job(event_id, TASK_TYPE.EVENT.value,
                              cron_exp, EventClass.message_broadcast.value, body)

    @patch("apscheduler.schedulers.background.BackgroundScheduler.reschedule_job", autospec=True)
    @patch("apscheduler.schedulers.background.BackgroundScheduler.modify_job", autospec=True)
    @patch("apscheduler.schedulers.background.BackgroundScheduler.start", autospec=True)
    def test_update_schedule(self, mock_start, mock_modify_job, mock_reschedule_job):
        from kairon.events.scheduler.kscheduler import KScheduler

        bot = "test_bot"
        user = "test_user"
        event_id = ObjectId().__str__()
        cron_exp = "21 11 1 4 1"
        body = {"bot": bot, "user": user, "event_id": event_id}
        scheduler = KScheduler()

        with patch.dict(Utility.environment["events"]["executor"], {"type": "aws_lambda"}):
            scheduler.update_job(event_id, TASK_TYPE.EVENT.value,
                                 EventClass.message_broadcast.value, body,"Asia/Calcutta",
                                 cron_exp)

            args, kwargs = mock_modify_job.call_args
            assert args[1] == event_id
            assert args[2] == 'kscheduler'

            assert kwargs['func'].__name__ == 'execute_task'
            assert kwargs['func'].__self__.__class__.__name__ == 'LambdaExecutor'
            assert kwargs['trigger']
            assert kwargs['args'][0] == 'message_broadcast'
            assert kwargs['args'][1] == {'bot': 'test_bot', 'user': 'test_user', 'event_id': event_id}
            assert kwargs['name'] == 'execute_task'

            args, kwargs = mock_reschedule_job.call_args
            assert args[1] == event_id
            assert args[2] == 'kscheduler'
            assert args[3]

    @patch("pymongo.collection.Collection.find_one")
    def test_update_schedule_not_found(self, mock_find_job):
        from kairon.events.scheduler.kscheduler import KScheduler

        bot = "test_bot"
        user = "test_user"
        event_id = "6425ca191eaaf86e3a7b5e3f"
        cron_exp = "21 11 1 4 1"
        body = {"bot": bot, "user": user, "event_id": event_id}
        scheduler = KScheduler()

        mock_find_job.return_value = {}
        with patch.dict(Utility.environment["events"]["executor"], {"type": "aws_lambda"}):
            with pytest.raises(AppException, match='No job by the id of 6425ca191eaaf86e3a7b5e3f was found'):
                scheduler.update_job(event_id, TASK_TYPE.EVENT.value,
                                     EventClass.message_broadcast.value, body, "Asia/Calcutta", cron_exp)

    @patch("pymongo.collection.Collection.find_one")
    @patch("pymongo.collection.Collection.update_one")
    def test_update_failure(self, mock_mongo, mock_find_job):
        from kairon.events.scheduler.kscheduler import KScheduler

        bot = "test_bot"
        user = "test_user"
        event_id = "6425ca191eaaf86e3a7b5e3f"
        cron_exp = "21 11 1 4 1"
        body = {"bot": bot, "user": user, "event_id": event_id}
        scheduler = KScheduler()

        def __mock_mongo_get_job(*args, **kwargs):
            return {'_id': event_id,
                    'job_state': b'\x80\x05\x95\xbf\x04\x00\x00\x00\x00\x00\x00}\x94(\x8c\x07version\x94K\x01\x8c\x02id\x94\x8c\x186425ca191eaaf86e3a7b5e3f\x94\x8c\x04func\x94\x8c9kairon.events.executors.lamda:LambdaExecutor.execute_task\x94\x8c\x07trigger\x94\x8c\x19apscheduler.triggers.cron\x94\x8c\x0bCronTrigger\x94\x93\x94)\x81\x94}\x94(h\x01K\x02\x8c\x08timezone\x94\x8c\x04pytz\x94\x8c\x02_p\x94\x93\x94(\x8c\x0cAsia/Kolkata\x94M\xbcRK\x00\x8c\x03LMT\x94t\x94R\x94\x8c\nstart_date\x94N\x8c\x08end_date\x94N\x8c\x06fields\x94]\x94(\x8c apscheduler.triggers.cron.fields\x94\x8c\tBaseField\x94\x93\x94)\x81\x94}\x94(\x8c\x04name\x94\x8c\x04year\x94\x8c\nis_default\x94\x88\x8c\x0bexpressions\x94]\x94\x8c%apscheduler.triggers.cron.expressions\x94\x8c\rAllExpression\x94\x93\x94)\x81\x94}\x94\x8c\x04step\x94Nsbaubh\x18\x8c\nMonthField\x94\x93\x94)\x81\x94}\x94(h\x1d\x8c\x05month\x94h\x1f\x89h ]\x94h"\x8c\x0fRangeExpression\x94\x93\x94)\x81\x94}\x94(h\'N\x8c\x05first\x94K\x04\x8c\x04last\x94K\x04ubaubh\x18\x8c\x0fDayOfMonthField\x94\x93\x94)\x81\x94}\x94(h\x1d\x8c\x03day\x94h\x1f\x89h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x01h3K\x01ubaubh\x18\x8c\tWeekField\x94\x93\x94)\x81\x94}\x94(h\x1d\x8c\x04week\x94h\x1f\x88h ]\x94h$)\x81\x94}\x94h\'Nsbaubh\x18\x8c\x0eDayOfWeekField\x94\x93\x94)\x81\x94}\x94(h\x1d\x8c\x0bday_of_week\x94h\x1f\x89h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x01h3K\x01ubaubh\x1a)\x81\x94}\x94(h\x1d\x8c\x04hour\x94h\x1f\x89h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x0bh3K\x0bubaubh\x1a)\x81\x94}\x94(h\x1d\x8c\x06minute\x94h\x1f\x89h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x15h3K\x15ubaubh\x1a)\x81\x94}\x94(h\x1d\x8c\x06second\x94h\x1f\x88h ]\x94h/)\x81\x94}\x94(h\'Nh2K\x00h3K\x00ubaube\x8c\x06jitter\x94Nub\x8c\x08executor\x94\x8c\x07default\x94\x8c\x04args\x94\x8c\x1dkairon.events.executors.lamda\x94\x8c\x0eLambdaExecutor\x94\x93\x94)\x81\x94\x8c\x11message_broadcast\x94}\x94(\x8c\x03bot\x94\x8c\x08test_bot\x94\x8c\x04user\x94\x8c\ttest_user\x94\x8c\x08event_id\x94h\x03u\x87\x94\x8c\x06kwargs\x94}\x94h\x1d\x8c\x0cexecute_task\x94\x8c\x12misfire_grace_time\x94M \x1c\x8c\x08coalesce\x94\x88\x8c\rmax_instances\x94K\x01\x8c\rnext_run_time\x94\x8c\x08datetime\x94\x8c\x08datetime\x94\x93\x94C\n\x07\xe9\x04\x01\x0b\x15\x00\x00\x00\x00\x94h\x0f(h\x10MXMK\x00\x8c\x03IST\x94t\x94R\x94\x86\x94R\x94u.'}

        with patch.dict(Utility.environment["events"]["executor"], {"type": "aws_lambda"}):
            mock_find_job.return_value = __mock_mongo_get_job()
            mongo_result = UpdateResult({"n": 0}, True)
            mock_mongo.return_value = mongo_result

            with pytest.raises(AppException, match='No job by the id of 6425ca191eaaf86e3a7b5e3f was found'):
                scheduler.update_job(event_id, TASK_TYPE.EVENT.value, EventClass.message_broadcast.value,
                                     body, "Asia/Calcutta",cron_exp)

    @patch("apscheduler.schedulers.background.BackgroundScheduler.remove_job", autospec=True)
    @patch("apscheduler.schedulers.background.BackgroundScheduler.start", autospec=True)
    @patch("pymongo.collection.Collection.delete_one")
    def test_delete_schedule(self, mock_mongo, mock_scheduler_start, mock_scheduler_remove):
        from kairon.events.scheduler.kscheduler import KScheduler

        event_id = ObjectId().__str__()
        scheduler = KScheduler()
        mongo_result = DeleteResult({"n": 1}, True)
        mock_mongo.return_value = mongo_result
        scheduler.delete_job(event_id)

        args, kwargs = mock_scheduler_remove.call_args
        assert args[1] == event_id
        assert kwargs['jobstore'] == 'kscheduler'

    @patch("pymongo.collection.Collection.delete_one")
    def test_delete_schedule_not_exists(self, mock_mongo):
        from kairon.events.scheduler.kscheduler import KScheduler

        bot = "test_bot"
        user = "test_user"
        event_id = ObjectId().__str__()
        scheduler = KScheduler()
        mongo_result = DeleteResult({"n": 0}, True)
        mock_mongo.return_value = mongo_result
        with pytest.raises(AppException, match=f'No job by the id of {event_id} was found'):
            scheduler.delete_job(event_id)

    @patch("pymongo.collection.Collection.find")
    def test_list_schedules_none(self, mock_jobstore):
        from kairon.events.scheduler.kscheduler import KScheduler

        bot = "test_bot"
        user = "test_user"
        scheduler = KScheduler()
        mock_jobstore.return_value = []
        assert scheduler.list_jobs() == []

    @patch("apscheduler.schedulers.base.BaseScheduler.add_job", autospec=True)
    @patch("apscheduler.schedulers.background.BackgroundScheduler.start", autospec=True)
    @patch("pymongo.collection.Collection.create_index")
    def test_add_one_time_job_success(self, mock_collection, mock_scheduler, mock_add_job):
        from kairon.events.scheduler.kscheduler import KScheduler
        bot = "test_bot"
        user = "test_user"
        event_id = ObjectId().__str__()
        run_at = "2099-12-31T23:59:59"
        body = {"bot": bot, "user": user, "event_id": event_id}
        scheduler = KScheduler()

        with patch.dict(Utility.environment["events"]["executor"], {"type": "aws_lambda"}):
            scheduler.add_one_time_job(event_id, TASK_TYPE.EVENT.value, run_at,
                                       EventClass.message_broadcast.value, body, "Asia/Kolkata")

            args, kwargs = mock_add_job.call_args

            assert kwargs["id"] == event_id
            assert kwargs["name"] == "execute_task"
            assert kwargs["jobstore"] == "kscheduler"


            pos_args = args[3]
            assert pos_args[0] == EventClass.message_broadcast.value
            assert pos_args[1] == body

            assert args[4] == {"task_type": TASK_TYPE.EVENT.value}

    @patch("apscheduler.schedulers.background.BackgroundScheduler.reschedule_job", autospec=True)
    @patch("apscheduler.schedulers.background.BackgroundScheduler.modify_job", autospec=True)
    @patch("apscheduler.schedulers.background.BackgroundScheduler.start", autospec=True)
    def test_update_schedule_epoch(self, mock_start, mock_modify_job, mock_reschedule_job):
        from kairon.events.scheduler.kscheduler import KScheduler
        bot = "test_bot"
        user = "test_user"
        event_id = ObjectId().__str__()
        timezone = "Asia/Calcutta"
        future_time = datetime.now(pytz.timezone(timezone)) + timedelta(minutes=5)

        body = {"bot": bot, "user": user, "event_id": event_id}
        scheduler = KScheduler()

        with patch.dict(Utility.environment["events"]["executor"], {"type": "aws_lambda"}):

            scheduler.update_job(
                event_id,
                TASK_TYPE.EVENT.value,
                EventClass.message_broadcast.value,
                body,
                timezone=timezone,
                run_at=future_time
            )
            args, kwargs = mock_modify_job.call_args
            assert args[1] == event_id
            assert args[2] == 'kscheduler'
            assert kwargs['func'].__name__ == 'execute_task'
            assert kwargs['func'].__self__.__class__.__name__ == 'LambdaExecutor'
            assert kwargs['trigger'].__class__.__name__ == 'DateTrigger'
            assert kwargs['args'][0] == 'message_broadcast'
            assert kwargs['args'][1] == body
            assert kwargs['name'] == 'execute_task'

            args, kwargs = mock_reschedule_job.call_args
            assert args[1] == event_id
            assert args[2] == 'kscheduler'
            assert args[3].__class__.__name__ == 'DateTrigger'

    @patch("apscheduler.schedulers.background.BackgroundScheduler.reschedule_job", autospec=True)
    @patch("apscheduler.schedulers.background.BackgroundScheduler.modify_job", autospec=True)
    @patch("apscheduler.schedulers.background.BackgroundScheduler.start", autospec=True)
    def test_update_schedule_app_exception(self, mock_start, mock_modify_job, mock_reschedule_job):
        from kairon.events.scheduler.kscheduler import KScheduler

        bot = "test_bot"
        user = "test_user"
        event_id = ObjectId().__str__()
        timezone = "Asia/Calcutta"

        body = {"bot": bot, "user": user, "event_id": event_id}
        scheduler = KScheduler()

        with patch.dict(Utility.environment["events"]["executor"], {"type": "aws_lambda"}):
            with pytest.raises(AppException) as exc_info:
                scheduler.update_job(
                    event_id,
                    TASK_TYPE.EVENT.value,
                    EventClass.message_broadcast.value,
                    body,
                    timezone=timezone

                )


            assert "Either cron_exp or run_at must be provided" in str(exc_info.value)

            mock_modify_job.assert_not_called()
            mock_reschedule_job.assert_not_called()


class TestResilientBackgroundScheduler:

    @patch("apscheduler.schedulers.base.BaseScheduler.remove_job")
    def test_survives_job_lookup_error_during_process_jobs(self, mock_super_remove):
        from kairon.events.scheduler import resilient_scheduler
        from kairon.events.scheduler.resilient_scheduler import ResilientBackgroundScheduler

        mock_super_remove.side_effect = JobLookupError("test_job_123")

        scheduler = ResilientBackgroundScheduler()
        # Simulate being on the APScheduler thread inside _process_jobs
        resilient_scheduler._local.in_process_jobs = True
        try:
            scheduler.remove_job("test_job_123")  # should NOT raise
        finally:
            resilient_scheduler._local.in_process_jobs = False

        mock_super_remove.assert_called_once()

    @patch("apscheduler.schedulers.base.BaseScheduler.remove_job")
    def test_reraises_job_lookup_error_outside_process_jobs(self, mock_super_remove):
        from kairon.events.scheduler import resilient_scheduler
        from kairon.events.scheduler.resilient_scheduler import ResilientBackgroundScheduler

        mock_super_remove.side_effect = JobLookupError("missing_job_456")

        scheduler = ResilientBackgroundScheduler()
        # Default: flag absent (not in _process_jobs) — must re-raise
        resilient_scheduler._local.in_process_jobs = False
        with pytest.raises(JobLookupError):
            scheduler.remove_job("missing_job_456")

    @patch("apscheduler.schedulers.background.BackgroundScheduler._process_jobs")
    def test_process_jobs_flag_set_and_reset(self, mock_super_process):
        from kairon.events.scheduler import resilient_scheduler
        from kairon.events.scheduler.resilient_scheduler import ResilientBackgroundScheduler

        scheduler = ResilientBackgroundScheduler()
        flag_during_call = {"value": None}

        def capture_flag(*args, **kwargs):
            flag_during_call["value"] = getattr(resilient_scheduler._local, 'in_process_jobs', False)
            return 0

        mock_super_process.side_effect = capture_flag
        scheduler._process_jobs()

        assert flag_during_call["value"] is True
        assert getattr(resilient_scheduler._local, 'in_process_jobs', False) is False

    @patch("apscheduler.schedulers.background.BackgroundScheduler._process_jobs")
    def test_process_jobs_resets_flag_on_exception(self, mock_super_process):
        from kairon.events.scheduler import resilient_scheduler
        from kairon.events.scheduler.resilient_scheduler import ResilientBackgroundScheduler

        scheduler = ResilientBackgroundScheduler()
        mock_super_process.side_effect = RuntimeError("unexpected")

        with pytest.raises(RuntimeError):
            scheduler._process_jobs()

        assert getattr(resilient_scheduler._local, 'in_process_jobs', False) is False


class TestSchedulerJobEventListener:

    @staticmethod
    def _capture_loguru(func):
        """Run func and return all loguru log messages as a single string."""
        import io
        from loguru import logger
        buf = io.StringIO()
        handler_id = logger.add(buf, format="{level} {message}", colorize=False)
        try:
            func()
        finally:
            logger.remove(handler_id)
        buf.seek(0)
        return buf.read()

    @patch("apscheduler.schedulers.background.BackgroundScheduler.start", autospec=True)
    def test_listener_logs_error_on_exception(self, mock_start):
        from kairon.events.scheduler.kscheduler import _on_job_event

        event = MagicMock()
        event.job_id = "job_abc"
        event.exception = ValueError("task failed")
        event.code = EVENT_JOB_ERROR

        output = self._capture_loguru(lambda: _on_job_event(event))
        assert "SCHEDULER_JOB_FAILED" in output

    @patch("apscheduler.schedulers.background.BackgroundScheduler.start", autospec=True)
    def test_listener_logs_warning_on_missed(self, mock_start):
        from kairon.events.scheduler.kscheduler import _on_job_event

        event = MagicMock()
        event.job_id = "job_def"
        event.exception = None
        event.code = EVENT_JOB_MISSED
        event.scheduled_run_time = "2026-10-07T14:30:00Z"

        output = self._capture_loguru(lambda: _on_job_event(event))
        assert "SCHEDULER_JOB_MISSED" in output

    @patch("apscheduler.schedulers.background.BackgroundScheduler.start", autospec=True)
    def test_listener_logs_info_on_executed(self, mock_start):
        from kairon.events.scheduler.kscheduler import _on_job_event

        event = MagicMock()
        event.job_id = "job_ghi"
        event.exception = None
        event.code = EVENT_JOB_EXECUTED

        output = self._capture_loguru(lambda: _on_job_event(event))
        assert "SCHEDULER_JOB_EXECUTED" in output

class TestResilientSchedulerIsolation:

    @patch("apscheduler.schedulers.base.BaseScheduler.remove_job")
    def test_swallowed_error_logs_warning(self, mock_super_remove):
        from kairon.events.scheduler import resilient_scheduler
        from kairon.events.scheduler.resilient_scheduler import ResilientBackgroundScheduler

        mock_super_remove.side_effect = JobLookupError("gone_job")
        scheduler = ResilientBackgroundScheduler()
        scheduler._logger = MagicMock()
        resilient_scheduler._local.in_process_jobs = True
        try:
            scheduler.remove_job("gone_job")
        finally:
            resilient_scheduler._local.in_process_jobs = False

        scheduler._logger.warning.assert_called_once()
        assert "gone_job" in scheduler._logger.warning.call_args[0]

    @patch("apscheduler.schedulers.base.BaseScheduler.remove_job")
    def test_flag_is_thread_local(self, mock_super_remove):
        """Flag set on scheduler thread must not leak to API thread."""
        from kairon.events.scheduler import resilient_scheduler
        from kairon.events.scheduler.resilient_scheduler import ResilientBackgroundScheduler

        mock_super_remove.side_effect = JobLookupError("job_x")
        scheduler = ResilientBackgroundScheduler()
        in_process = threading.Event()
        release = threading.Event()

        def scheduler_thread():
            resilient_scheduler._local.in_process_jobs = True
            in_process.set()
            release.wait(5)
            resilient_scheduler._local.in_process_jobs = False

        t = threading.Thread(target=scheduler_thread)
        t.start()
        try:
            assert in_process.wait(5)
            with pytest.raises(JobLookupError):
                scheduler.remove_job("job_x")
        finally:
            release.set()
            t.join()

    @patch("apscheduler.schedulers.base.BaseScheduler.remove_job")
    def test_other_exceptions_not_swallowed(self, mock_super_remove):
        from kairon.events.scheduler import resilient_scheduler
        from kairon.events.scheduler.resilient_scheduler import ResilientBackgroundScheduler

        mock_super_remove.side_effect = RuntimeError("boom")
        scheduler = ResilientBackgroundScheduler()
        resilient_scheduler._local.in_process_jobs = True
        try:
            with pytest.raises(RuntimeError):
                scheduler.remove_job("job_y")
        finally:
            resilient_scheduler._local.in_process_jobs = False

    @patch("apscheduler.schedulers.base.BaseScheduler.remove_job")
    def test_remove_job_success_passes_jobstore(self, mock_super_remove):
        from kairon.events.scheduler.resilient_scheduler import ResilientBackgroundScheduler

        ResilientBackgroundScheduler().remove_job("ok_job", jobstore="store1")
        mock_super_remove.assert_called_once_with("ok_job", jobstore="store1")


class TestResilientSchedulerUpdateJob:

    @staticmethod
    def _scheduler_with_memory_store():
        from apscheduler.jobstores.memory import MemoryJobStore
        from kairon.events.scheduler.resilient_scheduler import ResilientBackgroundScheduler

        scheduler = ResilientBackgroundScheduler()
        scheduler.add_jobstore(MemoryJobStore(), "mem")
        return scheduler, scheduler._jobstores["mem"]

    @staticmethod
    def _due_cron_job(job_id):
        job = MagicMock()
        job.id = job_id
        job.executor = "default"
        job.coalesce = True
        job._get_run_times.return_value = [datetime.now(pytz.utc)]
        job.trigger.get_next_fire_time.return_value = datetime.now(pytz.utc) + timedelta(hours=1)
        return job

    def test_update_job_swallowed_on_scheduler_thread(self):
        from kairon.events.scheduler import resilient_scheduler

        scheduler, store = self._scheduler_with_memory_store()
        scheduler._logger = MagicMock()
        job = MagicMock()
        job.id = "deleted_cron_job"
        resilient_scheduler._local.in_process_jobs = True
        try:
            store.update_job(job)  # job absent from store -> JobLookupError swallowed
        finally:
            resilient_scheduler._local.in_process_jobs = False

        scheduler._logger.warning.assert_called_once()
        assert "deleted_cron_job" in scheduler._logger.warning.call_args[0]

    def test_update_job_reraised_outside_process_jobs(self):
        scheduler, store = self._scheduler_with_memory_store()
        job = MagicMock()
        job.id = "missing_job"
        with pytest.raises(JobLookupError):
            store.update_job(job)

    def test_update_job_other_exceptions_not_swallowed(self):
        from kairon.events.scheduler import resilient_scheduler

        scheduler, store = self._scheduler_with_memory_store()
        resilient_scheduler._local.in_process_jobs = True
        try:
            with patch("apscheduler.jobstores.memory.MemoryJobStore.update_job", side_effect=RuntimeError("boom")):
                scheduler.add_jobstore(type(store)(), "mem2")
                with pytest.raises(RuntimeError):
                    scheduler._jobstores["mem2"].update_job(MagicMock())
        finally:
            resilient_scheduler._local.in_process_jobs = False

    def test_update_job_success_is_passed_through(self):
        from apscheduler.jobstores.memory import MemoryJobStore
        from kairon.events.scheduler.resilient_scheduler import ResilientBackgroundScheduler

        scheduler = ResilientBackgroundScheduler()
        store = MemoryJobStore()
        with patch.object(MemoryJobStore, "update_job") as mock_update:
            scheduler.add_jobstore(store, "mem")
            job = MagicMock()
            store.update_job(job)
        mock_update.assert_called_once_with(job)

    def test_add_jobstore_by_alias_is_guarded(self):
        from kairon.events.scheduler import resilient_scheduler
        from kairon.events.scheduler.resilient_scheduler import ResilientBackgroundScheduler

        scheduler = ResilientBackgroundScheduler()
        scheduler.add_jobstore("memory", "by_name")
        job = MagicMock()
        job.id = "gone"
        resilient_scheduler._local.in_process_jobs = True
        try:
            scheduler._jobstores["by_name"].update_job(job)
        finally:
            resilient_scheduler._local.in_process_jobs = False

    def test_process_jobs_survives_cron_job_deleted_mid_run(self):
        """End-to-end: job fires, is deleted before update_job, _process_jobs completes."""
        scheduler, store = self._scheduler_with_memory_store()
        job = self._due_cron_job("cron_deleted_mid_run")
        executor = MagicMock()
        scheduler._lookup_executor = MagicMock(return_value=executor)
        with patch.object(store, "get_due_jobs", return_value=[job]):
            scheduler._process_jobs()  # must not raise

        executor.submit_job.assert_called_once()
        job._modify.assert_called_once()

    def test_process_jobs_flag_reset_after_survived_update_error(self):
        from kairon.events.scheduler import resilient_scheduler

        scheduler, store = self._scheduler_with_memory_store()
        scheduler._lookup_executor = MagicMock(return_value=MagicMock())
        with patch.object(store, "get_due_jobs", return_value=[self._due_cron_job("j1")]):
            scheduler._process_jobs()

        assert getattr(resilient_scheduler._local, 'in_process_jobs', False) is False


class TestKSchedulerStart:

    def test_importing_events_utility_leaves_scheduler_not_running(self):
        """Regression: mail channel save imports kairon.events.utility in the Trainer API process;
        that import must never start a scheduler (it competed with the event server on the job store)."""
        import importlib
        import sys
        from kairon.events.scheduler.kscheduler import KScheduler

        original = sys.modules.pop("kairon.events.utility", None)
        try:
            importlib.import_module("kairon.events.utility")
        finally:
            # keep the original module: other tests patch classes reached through it
            if original is not None:
                sys.modules["kairon.events.utility"] = original
                setattr(sys.modules["kairon.events"], "utility", original)

        scheduler = KScheduler._KScheduler__scheduler
        assert scheduler.running is False
        assert getattr(scheduler, "_thread", None) is None
        assert KScheduler._KScheduler__watchdog is None

    def test_class_body_does_not_start_scheduler(self):
        """Importing KScheduler must have no side effect: no scheduler.start() / watchdog in the class body."""
        import ast
        import inspect
        from kairon.events.scheduler import kscheduler

        tree = ast.parse(inspect.getsource(kscheduler))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "KScheduler")
        class_level_calls = [ast.unparse(n.value) for n in cls.body if isinstance(n, ast.Expr)]
        class_level_calls += [ast.unparse(n.value) for n in cls.body if isinstance(n, ast.Assign)]
        assert not any(".start(" in call for call in class_level_calls)
        assert not any("_build_watchdog" in call for call in class_level_calls)
        assert kscheduler.KScheduler._KScheduler__watchdog is None
        assert kscheduler.KScheduler._KScheduler__scheduler.running is False

    def test_start_starts_scheduler_and_watchdog_once(self):
        from kairon.events.scheduler import kscheduler
        from kairon.events.scheduler.kscheduler import KScheduler

        mock_scheduler = MagicMock()
        mock_scheduler.running = False
        with patch.object(KScheduler, "_KScheduler__scheduler", mock_scheduler), \
                patch.object(KScheduler, "_KScheduler__watchdog", None), \
                patch.object(kscheduler, "_build_watchdog", return_value="wd") as mock_watchdog:
            KScheduler.start()
            mock_scheduler.start.assert_called_once()
            mock_watchdog.assert_called_once_with(mock_scheduler)
            assert KScheduler._KScheduler__watchdog == "wd"

            mock_scheduler.running = True
            KScheduler.start()
            mock_scheduler.start.assert_called_once()
            mock_watchdog.assert_called_once()


class TestSchedulerWatchdog:

    class _StopLoop(Exception):
        pass

    def _run_watchdog(self, scheduler, sleeps=2, env_interval=None, monkeypatch=None):
        """Build watchdog without starting a real thread; run its loop for `sleeps` iterations."""
        from kairon.events.scheduler import kscheduler

        if env_interval is not None:
            monkeypatch.setenv("SCHEDULER_WATCHDOG_INTERVAL", str(env_interval))
        with patch.object(kscheduler.threading, "Thread") as mock_thread:
            kscheduler._build_watchdog(scheduler)
        target = mock_thread.call_args.kwargs["target"]
        side_effect = [None] * (sleeps - 1) + [self._StopLoop()]
        # Patch the module's `time` reference, not the global time.sleep: leaked real watchdog
        # threads would otherwise consume side_effect items and cause StopIteration.
        with patch.object(kscheduler, "time") as mock_time:
            mock_time.sleep.side_effect = side_effect
            with pytest.raises(self._StopLoop):
                target()
        return mock_thread, mock_time.sleep

    def test_thread_is_daemon_and_started(self):
        from kairon.events.scheduler import kscheduler

        with patch.object(kscheduler.threading, "Thread") as mock_thread:
            result = kscheduler._build_watchdog(MagicMock())
        kwargs = mock_thread.call_args.kwargs
        assert kwargs["daemon"] is True
        assert kwargs["name"] == "SchedulerWatchdog"
        mock_thread.return_value.start.assert_called_once()
        assert result is mock_thread.return_value

    def test_restarts_dead_scheduler(self):
        scheduler = MagicMock()
        scheduler.running = False
        self._run_watchdog(scheduler, sleeps=2)
        assert scheduler.start.call_count == 1  # 2nd sleep aborts loop before 2nd check

    def test_no_restart_when_running(self):
        scheduler = MagicMock()
        scheduler.running = True
        self._run_watchdog(scheduler, sleeps=3)
        scheduler.start.assert_not_called()

    def test_revives_thread_when_dead_but_state_running(self):
        from kairon.events.scheduler import kscheduler

        scheduler = MagicMock()
        scheduler.running = True
        scheduler._thread.is_alive.return_value = False
        with patch.object(kscheduler, "_revive_scheduler_thread") as mock_revive:
            self._run_watchdog(scheduler, sleeps=2)
        mock_revive.assert_called_once_with(scheduler)
        scheduler.shutdown.assert_not_called()
        scheduler.start.assert_not_called()

    def test_revive_keeps_executor_and_runs_jobs_after_thread_death(self):
        """Real scheduler: kill the polling thread like prod did, revive it, jobs must still run."""
        from apscheduler.schedulers.background import BackgroundScheduler
        from kairon.events.scheduler import kscheduler

        ran = threading.Event()
        scheduler = BackgroundScheduler()
        with patch.object(BackgroundScheduler, "_process_jobs", side_effect=JobLookupError("x")):
            scheduler.start()
            scheduler._thread.join(5)
        try:
            assert scheduler.running is True
            assert not scheduler._thread.is_alive()
            executor = scheduler._executors["default"]

            kscheduler._revive_scheduler_thread(scheduler)
            assert scheduler._thread.is_alive()
            assert scheduler._executors["default"] is executor
            scheduler.add_job(ran.set)
            assert ran.wait(5)
        finally:
            scheduler.shutdown(wait=False)

    def test_no_restart_when_thread_alive(self):
        scheduler = MagicMock()
        scheduler.running = True
        scheduler._thread.is_alive.return_value = True
        self._run_watchdog(scheduler, sleeps=3)
        scheduler.shutdown.assert_not_called()
        scheduler.start.assert_not_called()

    def test_start_not_revive_when_scheduler_stopped(self):
        scheduler = MagicMock()
        scheduler.running = False
        scheduler._thread.is_alive.return_value = False
        self._run_watchdog(scheduler, sleeps=2)
        scheduler.shutdown.assert_not_called()
        assert scheduler.start.call_count == 1

    def test_restart_failure_does_not_kill_watchdog(self):
        scheduler = MagicMock()
        scheduler.running = False
        scheduler.start.side_effect = RuntimeError("start failed")
        # 3 sleeps -> 2 restart attempts, loop survives first failure
        self._run_watchdog(scheduler, sleeps=3)
        assert scheduler.start.call_count == 2

    def test_interval_from_env(self, monkeypatch):
        scheduler = MagicMock()
        scheduler.running = True
        _, mock_sleep = self._run_watchdog(scheduler, sleeps=1, env_interval=7, monkeypatch=monkeypatch)
        mock_sleep.assert_called_with(7)

    def test_interval_from_config_default(self, monkeypatch):
        monkeypatch.delenv("SCHEDULER_WATCHDOG_INTERVAL", raising=False)
        scheduler = MagicMock()
        scheduler.running = True
        with patch.dict(Utility.environment["events"]["scheduler"], {"watchdog_interval_seconds": 13}):
            _, mock_sleep = self._run_watchdog(scheduler, sleeps=1)
        mock_sleep.assert_called_with(13)


class TestReleaseOwnerOnRetirement:
    def test_drops_owner_when_job_gone(self):
        from kairon.events.scheduler.kscheduler import KScheduler

        with patch.object(KScheduler._KScheduler__scheduler, "get_job", return_value=None), \
             patch("kairon.events.scheduler.kscheduler.drop_job_owner") as drop:
            KScheduler._release_owner_if_retired("one-shot-job")
        drop.assert_called_once()
        assert drop.call_args.args[1] == "one-shot-job"

    def test_keeps_owner_when_job_still_scheduled(self):
        from kairon.events.scheduler.kscheduler import KScheduler

        with patch.object(KScheduler._KScheduler__scheduler, "get_job", return_value=MagicMock()), \
             patch("kairon.events.scheduler.kscheduler.drop_job_owner") as drop:
            KScheduler._release_owner_if_retired("recurring-job")
        drop.assert_not_called()

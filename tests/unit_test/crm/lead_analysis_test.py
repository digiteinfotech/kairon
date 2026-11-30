"""
Lead analysis: the dispatcher, the per-bot task, delivery to the CRM and where this code is allowed to run.
The LLM, the CRM connector, the event server, AWS and the conversation store are mocked.
"""
import json
import os
import pathlib
import time
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import mongomock
import pytest
from mongoengine import connect, disconnect

from kairon import Utility

os.environ["system_file"] = "./tests/testing_data/system.yaml"
Utility.load_environment()

from kairon.events.definitions.crm_lead_analysis import CRMLeadAnalysisEvent
from kairon.events.definitions.crm_lead_dispatch import CRMLeadDispatchEvent
from kairon.events.definitions.crm_lead_prompt_test import CRMLeadPromptTestEvent
from kairon.events.executors.factory import ExecutorFactory
from kairon.exceptions import AppException
from kairon.shared.constants import EventClass
from kairon.shared.crm import qualifier
from kairon.shared.crm.constants import LeadRecordStatus
from kairon.shared.crm.data_objects import (
    CRMClientDetails, CRMLeadAnalysisRecord, CRMLeadAnalysisState, CRMLeadPromptTest, CRMLeadQualificationConfig,
)
from kairon.shared.crm.processor import LeadAnalysisProcessor, lead_event_id
from kairon.shared.data.constant import EVENT_STATUS
from kairon.shared.data.data_objects import BotSettings
from kairon.shared.events.data_objects import ExecutorLogs

BOT, OTHER_BOT = "crm_lead_bot", "crm_lead_other"
GOOD = ('{"qualifies_as_lead": true, "confidence": 0.91, "reason": "Clear purchase intent.", '
        '"lead_fields": {"first_name": "Asha", "email": "Asha@Example.com", "phone": null, "company": null, "x": 1}}')
PUBLISH = "kairon.shared.crm.processor.CRMLeadPublisher.publish"
INVOKE = "kairon.shared.crm.qualifier.invoke_llm"
EVENT_SERVER = "kairon.shared.utils.Utility.request_event_server"


@pytest.fixture(autouse=True, scope="module")
def database():
    connect(**Utility.mongoengine_connection(Utility.environment["database"]["url"]))
    yield
    disconnect()


def make_bot(bot, enabled=True, tenant_status="COMPLETED"):
    BotSettings(bot=bot, user="u", enable_crm=enabled).save()
    CRMClientDetails(bot=bot, onboarding_status=tenant_status, site_name=f"{bot}.example.test",
                     lead_webhook_secret=Utility.encrypt_message("signing-value")).save()
    CRMLeadQualificationConfig(bot=bot, prompt="Wants to buy.", min_confidence=0.7).save()


@pytest.fixture(autouse=True)
def clean():
    def wipe():
        for model in (CRMClientDetails, CRMLeadQualificationConfig, CRMLeadAnalysisState, CRMLeadAnalysisRecord,
                      CRMLeadPromptTest):
            model.objects(bot__in=[BOT, OTHER_BOT]).delete()
        BotSettings.objects(bot__in=[BOT, OTHER_BOT]).delete()
        ExecutorLogs.objects(bot__in=[BOT, OTHER_BOT]).delete()

    wipe()
    CRMLeadAnalysisState.ensure_indexes()
    yield
    wipe()


@pytest.fixture
def tracker():
    client = mongomock.MongoClient("mongodb://localhost/test_tracker")
    collection = client["test_tracker"]["flattened_conversations"]

    def add(bot, sender, user_text="I want to buy, mail asha@example.com", age=600):
        collection.insert_one({"bot": bot, "type": "flattened", "sender_id": sender, "timestamp": time.time() - age,
                               "data": {"user_input": user_text, "bot_response": [{"text": "ok"}]}})

    with patch("kairon.history.processor.HistoryProcessor.get_mongo_connection", return_value=client):
        yield add


def delivered(status=202):
    return patch(PUBLISH, return_value={"status_code": status, "success": status in (200, 201, 202)})


def dispatch():
    with patch(EVENT_SERVER) as event_server:
        summary = CRMLeadDispatchEvent().execute()
    return summary, [c.args[1]["bot"] for c in event_server.call_args_list]


# --------------------------------------------------------------------------- dispatcher

def test_only_bots_with_new_conversations_are_triggered(tracker):
    make_bot(BOT)
    make_bot(OTHER_BOT)
    tracker(BOT, "sender1")

    summary, triggered = dispatch()

    assert triggered == [BOT]
    assert summary["triggered"] == 1 and summary["skipped_idle"] == 1


def test_a_bot_whose_conversations_were_already_analysed_is_not_triggered_again(tracker):
    make_bot(BOT)
    tracker(BOT, "sender1")
    with patch(INVOKE, return_value=GOOD), delivered():
        LeadAnalysisProcessor().run_bot(BOT)

    summary, triggered = dispatch()
    assert triggered == [] and summary["skipped_idle"] == 1

    tracker(BOT, "sender2", age=300)
    assert dispatch()[1] == [BOT]


def test_a_failed_lead_due_for_retry_triggers_the_bot(tracker):
    make_bot(BOT)
    CRMLeadAnalysisRecord(bot=BOT, sender_id="s", status=LeadRecordStatus.qualified.value,
                          next_attempt_at=datetime.utcnow() - timedelta(seconds=1)).save()

    assert dispatch()[1] == [BOT]


def test_locked_disabled_and_unprovisioned_bots_are_skipped(tracker):
    make_bot(BOT)
    tracker(BOT, "sender1")
    CRMLeadAnalysisState(bot=BOT, lease_owner="x", lease_until=datetime.utcnow() + timedelta(minutes=5)).save()
    make_bot(OTHER_BOT, enabled=False)
    tracker(OTHER_BOT, "sender1")

    summary, triggered = dispatch()

    assert triggered == []
    assert summary["skipped_locked"] == 1 and summary["skipped_not_ready"] == 1


def test_one_bot_failing_to_trigger_does_not_stop_the_others(tracker):
    for bot in (BOT, OTHER_BOT):
        make_bot(bot)
        tracker(bot, "sender1")

    def request(event_class, payload, **kwargs):
        if payload["bot"] == BOT:
            raise AppException("Lambda could not start the task")

    with patch(EVENT_SERVER, side_effect=request):
        summary = CRMLeadDispatchEvent().execute()

    assert summary["failed"] == 1 and summary["triggered"] == 1
    assert "could not start" in CRMLeadAnalysisState.objects(bot=BOT).get().last_error


def test_no_more_than_the_configured_number_of_bots_per_cycle(tracker, monkeypatch):
    monkeypatch.setitem(Utility.environment["crm"]["lead_analysis"], "max_bots_per_cycle", 1)
    for bot in (BOT, OTHER_BOT):
        make_bot(bot)
        tracker(bot, "sender1")

    summary, triggered = dispatch()

    assert len(triggered) == 1 and summary["deferred"] == 1


def test_the_dispatcher_analyses_nothing(tracker):
    make_bot(BOT)
    tracker(BOT, "sender1")
    with patch(INVOKE) as llm, patch(PUBLISH) as publish:
        dispatch()
    llm.assert_not_called()
    publish.assert_not_called()


def test_the_schedule_is_registered_with_the_configured_cron():
    with patch(EVENT_SERVER) as event_server:
        CRMLeadDispatchEvent.register_schedule()
    event_class, payload = event_server.call_args.args
    assert event_class == EventClass.crm_lead_dispatch and payload["event_id"] == "crm_lead_dispatch"
    assert event_server.call_args.kwargs["cron_exp"] == Utility.environment["crm"]["lead_analysis"]["cron"]


# --------------------------------------------------------------------------- per-bot task

def test_a_qualified_lead_is_posted_once_even_when_the_task_is_run_again(tracker):
    make_bot(BOT)
    tracker(BOT, "sender1")
    with patch(INVOKE, return_value=GOOD) as llm, delivered() as publish:
        CRMLeadAnalysisEvent(BOT, "u").execute()
        CRMLeadAnalysisEvent(BOT, "u").execute()

    assert publish.call_count == 1 and llm.call_count == 1
    url, secret, site, event_type, event_id, payload = publish.call_args.args
    assert url.endswith("kairon_connector.api.v1.webhook.receive_event") and site == f"{BOT}.example.test"
    assert (event_type, event_id) == ("lead.qualified", lead_event_id(BOT, "sender1"))
    assert secret == "signing-value" and payload["lead_data"]["email"] == "asha@example.com"
    record = CRMLeadAnalysisRecord.objects(bot=BOT).get()
    assert record.status == LeadRecordStatus.dispatched.value and not record.lead_fields


def test_a_retry_after_a_failed_post_uses_the_same_event_id_and_no_second_llm_call(tracker):
    make_bot(BOT)
    tracker(BOT, "sender1")
    with patch(INVOKE, return_value=GOOD) as llm, delivered(503) as first:
        LeadAnalysisProcessor().run_bot(BOT)
    CRMLeadAnalysisRecord.objects(bot=BOT).update(set__next_attempt_at=datetime.utcnow() - timedelta(seconds=1))
    with patch(INVOKE, return_value=GOOD) as llm_again, delivered() as second:
        LeadAnalysisProcessor().run_bot(BOT)

    assert llm.call_count == 1 and llm_again.call_count == 0
    assert first.call_args.args[4] == second.call_args.args[4]


def test_the_lock_prevents_a_second_run_and_a_stale_lock_is_taken_over(tracker):
    make_bot(BOT)
    tracker(BOT, "sender1")
    CRMLeadAnalysisState(bot=BOT, lease_owner="other", lease_until=datetime.utcnow() + timedelta(minutes=5)).save()
    with patch(INVOKE, return_value=GOOD), delivered() as publish:
        assert LeadAnalysisProcessor().run_bot(BOT) is None
        publish.assert_not_called()

        CRMLeadAnalysisState.objects(bot=BOT).update(set__lease_until=datetime.utcnow() - timedelta(seconds=1))
        assert LeadAnalysisProcessor().run_bot(BOT)["dispatched"] == 1
    state = CRMLeadAnalysisState.objects(bot=BOT).get()
    assert state.lease_until is None and state.lease_owner is None


def test_a_failing_sender_is_recorded_and_does_not_fail_the_run(tracker):
    make_bot(BOT)
    tracker(BOT, "sender1", age=700)
    tracker(BOT, "sender2", age=600)
    with patch(INVOKE, side_effect=["not json", GOOD]), delivered():
        stats = LeadAnalysisProcessor().run_bot(BOT)

    assert stats["errors"] == 1 and stats["dispatched"] == 1
    failed = CRMLeadAnalysisRecord.objects(bot=BOT, sender_id="sender1").get()
    assert failed.status == LeadRecordStatus.analysis_failed.value and failed.next_attempt_at


def test_each_run_is_recorded_in_the_executor_logs(tracker):
    make_bot(BOT)
    CRMLeadAnalysisEvent(BOT, "u").execute()
    with patch.object(LeadAnalysisProcessor, "run_bot", side_effect=RuntimeError("boom")):
        with pytest.raises(RuntimeError):
            CRMLeadAnalysisEvent(BOT, "u").execute()

    logs = ExecutorLogs.objects(bot=BOT, event_class=EventClass.crm_lead_analysis.value)
    assert sorted(log.status for log in logs) == [EVENT_STATUS.COMPLETED.value, EVENT_STATUS.FAIL.value]


# --------------------------------------------------------------------------- executors

def test_standalone_runs_the_task_without_aws(tracker, monkeypatch):
    make_bot(BOT)
    tracker(BOT, "sender1")
    monkeypatch.setitem(Utility.environment["events"]["executor"], "type", "standalone")
    actor = MagicMock()
    actor.execute.side_effect = lambda fn, **kwargs: fn(**kwargs)
    with patch("kairon.events.executors.standalone.ActorFactory.get_instance", return_value=actor), \
            patch(INVOKE, return_value=GOOD), delivered() as publish:
        ExecutorFactory.get_executor().execute_task(EventClass.crm_lead_analysis, {"bot": BOT, "user": "u"})

    assert publish.call_count == 1


def test_lambda_executor_invokes_the_configured_function_with_the_standard_payload(monkeypatch):
    monkeypatch.setitem(Utility.environment["events"]["executor"], "type", "aws_lambda")
    monkeypatch.setitem(Utility.environment["events"]["task_definition"], "crm_lead_analysis", "lead-analysis-fn")
    aws = MagicMock()
    aws.client.return_value.invoke.return_value = {
        "StatusCode": 200, "Payload": MagicMock(read=lambda: json.dumps({"statusCode": 200, "body": "success"}))}
    with patch("kairon.shared.cloud.utils.Session", return_value=aws):
        ExecutorFactory.get_executor().execute_task(EventClass.crm_lead_analysis, {"bot": BOT, "user": "u"},
                                                    task_type="Event")

    call = aws.client.return_value.invoke.call_args.kwargs
    assert call["FunctionName"] == "lead-analysis-fn"
    assert json.loads(call["Payload"]) == [{"name": "BOT", "value": BOT}, {"name": "USER", "value": "u"}]


# --------------------------------------------------------------------------- prompt test

def test_a_prompt_test_stores_its_result_and_posts_nothing():
    test = CRMLeadPromptTest(bot=BOT, user="staff", prompt="Wants to buy.",
                             conversation=[{"user": "mail asha@example.com, I want to buy"}]).save()
    with patch(INVOKE, return_value=GOOD), patch(PUBLISH) as publish:
        CRMLeadPromptTestEvent(BOT, "staff", test_id=str(test.id)).execute()

    test.reload()
    assert test.status == EVENT_STATUS.COMPLETED.value
    assert test.result["qualifies_as_lead"] is True and test.result["dispatched"] is False
    publish.assert_not_called()
    assert CRMLeadAnalysisRecord.objects(bot=BOT).count() == 0


def test_a_failing_prompt_test_is_reported_on_the_record():
    test = CRMLeadPromptTest(bot=BOT, user="staff", prompt="p", conversation=[{"user": "hi"}]).save()
    with patch(INVOKE, return_value="nonsense"):
        CRMLeadPromptTestEvent(BOT, "staff", test_id=str(test.id)).execute()

    test.reload()
    assert test.status == EVENT_STATUS.FAIL.value and "not valid JSON" in test.exception


# --------------------------------------------------------------------------- the LLM call and what leaves Kairon

def test_the_llm_is_called_through_process_instruction_without_logging_the_answer():
    secret = MagicMock(models=[Utility.environment["crm"]["lead_analysis"]["model"]])
    with patch("kairon.shared.crm.qualifier.LLMSecret.objects") as objects, patch(
            "kairon.shared.pyscript.callback_pyscript_utils.CallbackScriptUtility.process_instruction",
            return_value=GOOD) as call:
        objects.return_value.first.return_value = secret
        qualifier.invoke_llm(BOT, "u", "content")

    assert call.call_args.args[:4] == (["content"], "{document}", "completion", secret.models[0])
    assert call.call_args.kwargs["log_response"] is False
    assert call.call_args.kwargs["system_prompt"].startswith("You classify chatbot conversations")
    assert call.call_args.kwargs["timeout"] == Utility.environment["crm"]["lead_analysis"]["llm_timeout_seconds"]


@pytest.mark.parametrize("options,messages,logged", [
    ({}, [{"role": "user", "content": "doc"}], True),
    ({"system_prompt": "s", "timeout": 5, "log_response": False},
     [{"role": "system", "content": "s"}, {"role": "user", "content": "doc"}], False),
])
def test_process_instruction_options_change_nothing_unless_set(options, messages, logged, monkeypatch):
    from kairon.shared.pyscript.callback_pyscript_utils import CallbackScriptUtility

    monkeypatch.setitem(Utility.environment["llm"], "url", "http://llm.test")
    response = MagicMock(json=lambda: {"formatted_response": "private answer"})
    with patch("kairon.shared.admin.data_objects.LLMSecret.objects"), \
            patch("kairon.shared.utils.Utility.decrypt_message", return_value="k"), \
            patch("requests.request", return_value=response) as request, \
            patch("kairon.shared.pyscript.callback_pyscript_utils.logger") as log:
        CallbackScriptUtility.process_instruction(["doc"], "{document}", "completion", "m", bot=BOT, user="u",
                                                  **options)

    assert request.call_args.kwargs["json"]["messages"] == messages
    assert request.call_args.kwargs.get("timeout") == options.get("timeout")
    assert ("timeout" in request.call_args.kwargs) is bool(options.get("timeout"))
    assert log.info.called is logged


def test_credentials_are_redacted_before_text_leaves_kairon():
    text = qualifier.redact_sensitive("password: hunter2secret card 4111 1111 1111 1111 mail a@example.com")
    assert "hunter2secret" not in text and "4111" not in text and "a@example.com" in text


def test_the_post_is_signed_and_routed_by_host():
    from kairon.shared.crm.publisher import CRMLeadPublisher

    with patch("requests.post", return_value=MagicMock(status_code=202)) as post:
        CRMLeadPublisher.publish("http://bench.test/x", "signing-value", "acme.example.test", "lead.qualified",
                                 "evt_1", {"a": 1})

    headers, body = post.call_args.kwargs["headers"], post.call_args.kwargs["data"]
    expected = CRMLeadPublisher.calculate_signature("signing-value", headers["X-Kairon-Timestamp"], body)
    assert headers["X-Kairon-Signature"] == f"sha256={expected}"
    assert headers["Host"] == "acme.example.test" and json.loads(body)["event_id"] == "evt_1"


# --------------------------------------------------------------------------- where this code may run

def test_no_request_handler_of_the_api_action_or_chat_server_reaches_lead_analysis():
    markers = ("kairon.shared.crm", "crm_lead", "CRMLead", "LeadAnalysis")
    offenders = []
    for folder in ("kairon/api", "kairon/actions", "kairon/chat", "kairon/history", "kairon/shared/chat"):
        for path in pathlib.Path(folder).rglob("*.py"):
            source = path.read_text()
            offenders += [f"{path}: {marker}" for marker in markers if marker in source]
    assert offenders == []

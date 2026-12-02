"""
Lead analysis: the dispatcher, the per-bot task, delivery to the CRM and where this code is allowed to run.
The LLM, the CRM connector, the event server, AWS and the conversation store are mocked.
"""
import json
import pathlib
import time
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import mongomock
import pytest
from mongoengine import connect, disconnect

from kairon import Utility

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
SEND = "kairon.shared.crm.processor.CRMLeadSender.send"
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
    return patch(SEND, return_value={"status_code": status, "success": status in (200, 201, 202)})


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
    # only the error type is stored: the text may quote chat or contact data
    assert CRMLeadAnalysisState.objects(bot=BOT).get().last_error == "trigger: AppException"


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
    with patch(INVOKE) as llm, patch(SEND) as send:
        dispatch()
    llm.assert_not_called()
    send.assert_not_called()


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
    with patch(INVOKE, return_value=GOOD) as llm, delivered() as send:
        CRMLeadAnalysisEvent(BOT, "u").execute()
        CRMLeadAnalysisEvent(BOT, "u").execute()

    assert send.call_count == 1 and llm.call_count == 1
    url, secret, site, event_type, event_id, payload = send.call_args.args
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
    with patch(INVOKE, return_value=GOOD), delivered() as send:
        assert LeadAnalysisProcessor().run_bot(BOT) is None
        send.assert_not_called()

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
    with patch.object(LeadAnalysisProcessor, "run_bot", side_effect=RuntimeError("jane@example.com said hi")):
        with pytest.raises(AppException, match="RuntimeError") as raised:
            CRMLeadAnalysisEvent(BOT, "u").execute()
    assert "jane@example.com" not in str(raised.value) and raised.value.__suppress_context__

    logs = ExecutorLogs.objects(bot=BOT, event_class=EventClass.crm_lead_analysis.value)
    assert sorted(log.status for log in logs) == [EVENT_STATUS.COMPLETED.value, EVENT_STATUS.FAIL.value]
    assert "jane@example.com" not in str([log.to_mongo() for log in logs])


# --------------------------------------------------------------------------- executors

def test_standalone_runs_the_task_without_aws(tracker, monkeypatch):
    make_bot(BOT)
    tracker(BOT, "sender1")
    monkeypatch.setitem(Utility.environment["events"]["executor"], "type", "standalone")
    actor = MagicMock()
    actor.execute.side_effect = lambda fn, **kwargs: fn(**kwargs)
    with patch("kairon.events.executors.standalone.ActorFactory.get_instance", return_value=actor), \
            patch(INVOKE, return_value=GOOD), delivered() as send:
        ExecutorFactory.get_executor().execute_task(EventClass.crm_lead_analysis, {"bot": BOT, "user": "u"})

    assert send.call_count == 1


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
    with patch(INVOKE, return_value=GOOD), patch(SEND) as send:
        CRMLeadPromptTestEvent(BOT, "staff", test_id=str(test.id)).execute()

    test.reload()
    assert test.status == EVENT_STATUS.COMPLETED.value
    assert test.result["qualifies_as_lead"] is True and test.result["dispatched"] is False
    send.assert_not_called()
    assert CRMLeadAnalysisRecord.objects(bot=BOT).count() == 0


def test_a_failing_prompt_test_is_reported_on_the_record():
    test = CRMLeadPromptTest(bot=BOT, user="staff", prompt="p", conversation=[{"user": "hi"}]).save()
    with patch(INVOKE, return_value="nonsense"):
        CRMLeadPromptTestEvent(BOT, "staff", test_id=str(test.id)).execute()

    test.reload()
    assert test.status == EVENT_STATUS.FAIL.value and "not valid JSON" in test.exception


def test_the_llm_is_asked_through_the_callback_lambda_without_recording_the_conversation():
    answer = {"bot_response": {"formatted_response": "answer"}}
    with patch("kairon.shared.crm.qualifier.LLMSecret.objects") as objects, patch(
            "kairon.shared.actions.utils.ActionUtility.run_pyscript", return_value=answer) as run:
        model = Utility.environment["crm"]["lead_analysis"]["model"]
        objects.return_value.first.return_value = MagicMock(models=[model])
        assert qualifier.invoke_llm(BOT, "user", "the conversation") == "answer"

    script, context = run.call_args.args
    assert script == "bot_response = get_completion(llm_type, body)"
    assert run.call_args.kwargs == {"record": False}
    assert context["bot"] == BOT and context["body"]["hyperparameters"] == {"temperature": 0, "model": model}
    assert [m["role"] for m in context["body"]["messages"]] == ["system", "user"]


@pytest.mark.parametrize("record, stored", [(True, 2), (False, 0)])
def test_a_lambda_call_is_stored_only_when_recording(record, stored, monkeypatch):
    from kairon.shared.cloud.utils import CloudUtility

    monkeypatch.setitem(Utility.environment["events"]["task_definition"], "pyscript_evaluator", "callback")
    payload = MagicMock(read=lambda: b'{"statusCode": 200, "body": {"bot_response": "private"}}')
    with patch("kairon.shared.cloud.utils.Session") as session, \
            patch.object(CloudUtility, "log_task") as log_task, patch("kairon.shared.cloud.utils.logger") as log:
        session.return_value.client.return_value.invoke.return_value = {"StatusCode": 200, "Payload": payload}
        response = CloudUtility.trigger_lambda("pyscript_evaluator", {"source_code": "x"}, record=record)

    assert response["Payload"]["body"] == {"bot_response": "private"}
    assert log_task.call_count == stored and log.info.called is record


def test_credentials_are_redacted_before_text_leaves_kairon():
    text = qualifier.redact_sensitive("password: hunter2secret card 4111 1111 1111 1111 mail a@example.com")
    assert "hunter2secret" not in text and "4111" not in text and "a@example.com" in text


def test_the_post_is_signed_and_routed_by_host():
    from kairon.shared.crm.lead_sender import CRMLeadSender

    with patch("requests.post", return_value=MagicMock(status_code=202)) as post:
        CRMLeadSender.send("http://bench.test/x", "signing-value", "acme.example.test", "lead.qualified",
                           "evt_1", {"a": 1})

    headers, body = post.call_args.kwargs["headers"], post.call_args.kwargs["data"]
    expected = CRMLeadSender.calculate_signature("signing-value", headers["X-Kairon-Timestamp"], body)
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


def test_a_phone_number_with_a_plus_is_not_masked_as_a_card():
    luhn_valid_phone = "+4111111111111111"       # 16 digits that also pass the card checksum
    assert qualifier.redact_sensitive(f"call me on {luhn_valid_phone}") == f"call me on {luhn_valid_phone}"
    assert "[REDACTED]" in qualifier.redact_sensitive("card 4111 1111 1111 1111")


def test_a_company_name_may_hold_digits_and_symbols():
    from kairon.shared.crm.models import LeadFields
    fields = LeadFields(company=" 3M & Co ", first_name="3M")
    assert fields.company == "3M & Co" and fields.first_name is None


def test_a_failure_to_record_a_trigger_failure_does_not_stop_the_other_bots():
    processor = MagicMock()
    processor.purge_expired_lead_data.return_value = 0
    processor.bots_least_recently_run_first.return_value = ["a", "b"]
    processor.ready_tenant.side_effect = RuntimeError("boom")
    processor.record_trigger_failure.side_effect = RuntimeError("db down")
    with patch("kairon.events.definitions.crm_lead_dispatch.LeadAnalysisProcessor", return_value=processor):
        summary = CRMLeadDispatchEvent().execute()
    assert summary["failed"] == 2 and processor.ready_tenant.call_count == 2


def test_the_watchdog_updates_the_log_of_the_active_run():
    from kairon.cli import crm_lead_analysis as cli
    event = CRMLeadAnalysisEvent(BOT, "u")
    event.executor_log_id = "log-1"
    with patch.object(event, "log") as log, patch.object(cli.os, "_exit") as leave, \
            patch.object(cli, "lead_config", return_value=0):
        timer = cli._start_watchdog(event)
        timer.join(2)
    assert log.call_args.kwargs["executor_log_id"] == "log-1" and leave.called


def test_record_false_reaches_the_callback_server_on_the_http_path():
    from kairon.shared.actions.utils import ActionUtility
    with patch.dict(Utility.environment["evaluator"]["pyscript"], {"trigger_task": False}), \
            patch("kairon.shared.actions.utils.Utility.execute_http_request",
                  return_value={"statusCode": 200, "body": {}}) as call:
        ActionUtility.run_pyscript("x = 1", {}, record=False)
        assert call.call_args.kwargs["request_body"]["record"] is False
        ActionUtility.run_pyscript("x = 1", {})
        assert "record" not in call.call_args.kwargs["request_body"]


def test_main_pyscript_logs_nothing_when_record_is_false():
    from kairon.async_callback.utils import CallbackUtility
    with patch("kairon.async_callback.utils.logger") as log, \
            patch.object(CallbackUtility, "execute_main_pyscript", return_value={"a": 1}) as run:
        CallbackUtility.main_pyscript_handler({"source_code": "x=1", "predefined_objects": {"s": 1},
                                               "record": False}, None)
        assert run.call_args.kwargs["record"] is False
    log.info.assert_not_called()


def test_a_sender_in_backoff_is_left_alone_until_it_is_due(tracker):
    record = CRMLeadAnalysisRecord(bot=BOT, sender_id="s", status=LeadRecordStatus.analysis_failed.value,
                                   last_message_ts=100.0, next_attempt_at=datetime.utcnow() + timedelta(hours=1))
    job = (BOT, 200.0, MagicMock(), MagicMock(), {"errors": 0, "analysed": 0})
    with patch("kairon.shared.crm.processor.ConversationSource.history") as history:
        processor = LeadAnalysisProcessor()
        assert processor._acquire(BOT)
        assert processor._process_sender(job, "s", 100.0, record) is False
    history.assert_not_called()


def test_an_unexpected_failure_leaves_a_retryable_record_for_a_new_sender(tracker):
    stats = {"errors": 0, "analysed": 0}
    job = (BOT, 200.0, MagicMock(), MagicMock(), stats)
    with patch("kairon.shared.crm.processor.ConversationSource.history", side_effect=RuntimeError("boom")):
        processor = LeadAnalysisProcessor()
        assert processor._acquire(BOT)
        processor._process_sender(job, "fresh-sender", 150.0, None)
    saved = CRMLeadAnalysisRecord.objects(bot=BOT, sender_id="fresh-sender").get()
    assert saved.status == LeadRecordStatus.analysis_failed.value and saved.next_attempt_at
    assert saved.last_error == "processing: RuntimeError" and stats["errors"] == 1


def test_the_watchdog_ends_the_process_even_when_the_log_hangs():
    from kairon.cli import crm_lead_analysis as cli
    event = CRMLeadAnalysisEvent(BOT, "u")
    with patch.object(event, "log", side_effect=lambda *a, **k: time.sleep(5)), \
            patch.object(cli.os, "_exit") as leave, patch.object(cli, "lead_config", return_value=0), \
            patch.object(cli, "LOG_WAIT_SECONDS", 0.1):
        cli._start_watchdog(event).join(2)
        time.sleep(0.5)
    leave.assert_called_once_with(cli.TIMEOUT_EXIT_CODE)


def test_a_run_whose_lease_ran_out_stops_before_it_contacts_the_crm(tracker):
    from kairon.shared.crm.processor import LeaseLost
    CRMLeadAnalysisState.objects(bot=BOT).update_one(
        upsert=True, set__lease_owner="someone-else", set__lease_until=datetime.utcnow() + timedelta(minutes=5))
    job = (BOT, 200.0, MagicMock(), MagicMock(), {"errors": 0, "analysed": 0})
    with patch(SEND) as send, pytest.raises(LeaseLost):
        LeadAnalysisProcessor(worker_id="me")._process_sender(job, "s", 150.0, None)
    send.assert_not_called()


def test_a_prompt_test_that_does_not_exist_is_an_error(tracker):
    from kairon.shared.crm.processor import LeadPromptTestProcessor
    with pytest.raises(AppException, match="not found"):
        LeadPromptTestProcessor.run("crm_lead_bot", "5f50fd0a56b698ca10d35d2e")


def test_a_run_that_lost_its_lease_writes_no_result(tracker):
    from kairon.shared.crm.processor import LeaseLost
    CRMLeadAnalysisState.objects(bot=BOT).update_one(
        upsert=True, set__lease_owner="someone-else", set__lease_until=datetime.utcnow() + timedelta(minutes=5))
    processor = LeadAnalysisProcessor(worker_id="me")
    record = CRMLeadAnalysisRecord(bot=BOT, sender_id="late", status=LeadRecordStatus.analysis_failed.value)
    with pytest.raises(LeaseLost):
        processor._fail(record, "dispatch: HTTP 503", {"errors": 0})
    with pytest.raises(LeaseLost):
        processor._record_delivery(record, "evt", {"status_code": 200, "success": True}, {"dispatched": 0})
    assert CRMLeadAnalysisRecord.objects(bot=BOT, sender_id="late").count() == 0


def test_a_write_from_an_older_lease_never_overwrites_a_newer_one(tracker):
    from kairon.shared.crm.processor import LeaseLost
    CRMLeadAnalysisState.objects(bot=BOT).delete()
    older, newer = LeadAnalysisProcessor(worker_id="older"), LeadAnalysisProcessor(worker_id="newer")
    assert older._acquire(BOT)
    record = CRMLeadAnalysisRecord(bot=BOT, sender_id="fenced", status=LeadRecordStatus.analysis_failed.value)
    older._save(record)
    stale = CRMLeadAnalysisRecord.objects(bot=BOT, sender_id="fenced").get()
    CRMLeadAnalysisState.objects(bot=BOT).update(set__lease_until=datetime.utcnow() - timedelta(seconds=1))
    assert newer._acquire(BOT) and newer.generation > older.generation
    fresh = CRMLeadAnalysisRecord.objects(bot=BOT, sender_id="fenced").get()
    fresh.status = LeadRecordStatus.qualified.value
    newer._save(fresh)
    # the older run's own lease check would also fail here; the fence is what holds when it passes
    stale.status = LeadRecordStatus.failed_permanent.value
    with patch.object(LeadAnalysisProcessor, "_require_lease"), pytest.raises(LeaseLost):
        older._save(stale)
    assert CRMLeadAnalysisRecord.objects(bot=BOT, sender_id="fenced").get().status == LeadRecordStatus.qualified.value

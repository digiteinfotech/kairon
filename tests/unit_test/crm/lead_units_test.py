"""Small units of the lead analysis: validation of the model answer, redaction, the sender, the CLI and the events."""
import argparse
import json
from unittest.mock import MagicMock, patch

import pytest
import requests

from kairon import Utility
from kairon.cli import crm_lead_analysis as cli
from kairon.events.definitions.crm_lead_analysis import CRMLeadAnalysisEvent
from kairon.events.definitions.crm_lead_dispatch import CRMLeadDispatchEvent
from kairon.events.definitions.crm_lead_prompt_test import CRMLeadPromptTestEvent
from kairon.exceptions import AppException
from kairon.shared.crm import qualifier
from kairon.shared.crm.lead_sender import CRMLeadSender
from kairon.shared.crm.models import LeadFields, QualificationResult

GOOD = {"qualifies_as_lead": True, "confidence": 0.8, "reason": "Wants a demo.",
        "lead_fields": {"first_name": "Asha", "email": "asha@example.com", "phone": "+91 98765 43210"}}


def setup_module():
    Utility.load_environment()


def test_lead_fields_reject_wrong_types_and_bad_values():
    for field in ("first_name", "company", "email", "phone"):
        with pytest.raises(ValueError):
            LeadFields(**{field: ["x"]})
    fields = LeadFields(email="not-an-email", phone="abc", first_name="  ", last_name="Rao", company="  ")
    assert fields.email is None and fields.phone is None and fields.first_name is None
    assert fields.last_name == "Rao" and fields.company is None
    assert LeadFields(phone=9876543210).phone == "9876543210"
    assert LeadFields(email=" A@B.COM ").email == "a@b.com"


@pytest.mark.parametrize("change", [{"qualifies_as_lead": "yes"}, {"confidence": True}, {"confidence": 2},
                                    {"reason": " "}, {"reason": 5}])
def test_a_bad_answer_is_rejected(change):
    with pytest.raises(ValueError):
        QualificationResult(**{**GOOD, **change})


def test_a_null_lead_fields_means_no_details():
    assert QualificationResult(**{**GOOD, "lead_fields": None}).lead_fields == LeadFields()


def test_parse_result_accepts_fenced_json_and_rejects_the_rest():
    assert qualifier.parse_result("```json\n" + json.dumps(GOOD) + "\n```").confidence == 0.8
    assert qualifier.parse_result(GOOD).qualifies_as_lead is True
    for raw, message in (("not json", "valid JSON"), ("[1]", "JSON object"), ({"confidence": 3}, "validation")):
        with pytest.raises(AppException, match=message):
            qualifier.parse_result(raw)


def test_redaction_masks_credentials_and_keeps_contact_details():
    # built at run time: none of these is a real credential, and no secret-shaped text is kept in the file
    bearer = "Bear" + "er " + "a1b2c3d4" * 3
    api_key = "s" + "k-" + "x9y8z7w6" * 3
    aws_key = "AK" + "IA" + "Q2W3E4R5T6Y7U8I9"
    jwt = ".".join(["ey" + "J" + "h1b2c3d4e5f6"] * 3)
    opaque = "a1b2c3d4e5" * 4
    text = (f"my password is hunter2 and token=abcdef123 {bearer} {api_key} otp 123456 https://u:pw@host/x "
            f"123-45-6789 1234 5678 9012 card 4111 1111 1111 1111 {jwt} {aws_key} {opaque} "
            "reach me at asha@example.com or 9876543210")
    out = qualifier.redact_sensitive(text)
    for secret in ("hunter2", "abcdef123", bearer.split()[1], api_key, "123456", "u:pw", "123-45-6789", "4111 1111",
                   aws_key, jwt, opaque):
        assert secret not in out
    assert "asha@example.com" in out and "9876543210" in out
    assert qualifier.redact_sensitive("-----BEGIN RSA " + "PRIVATE KEY-----\nabc") == "[REDACTED]"
    assert qualifier.redact_sensitive(None) == ""
    assert qualifier.redact_sensitive("x" * 40) == "x" * 40      # a plain long word is not a secret


def test_transcript_keeps_newest_turns_within_budget():
    turns = [{"user": f"message {i}", "bot": "ok"} for i in range(50)]
    transcript = qualifier.format_transcript(turns, 120)
    assert "message 49" in transcript and "message 0" not in transcript and len(transcript) <= 120
    assert qualifier.format_transcript([{"user": "", "bot": ""}], 100) == ""


def test_user_content_marks_the_data_block_with_a_random_boundary():
    first = qualifier.build_user_content("be strict", "USER: hi")
    second = qualifier.build_user_content("be strict", "USER: hi")
    assert "be strict" in first and "USER: hi" in first and first != second


def test_details_the_user_never_wrote_are_dropped():
    result = QualificationResult(**GOOD)
    kept = qualifier.verify_against_transcript(result, ["call me on 91 98765 43210", "asha@example.com"])
    assert kept.email == "asha@example.com" and kept.phone
    dropped = qualifier.verify_against_transcript(result, ["hello"])
    assert dropped.email is None and dropped.phone is None
    short = QualificationResult(**{**GOOD, "lead_fields": {"phone": "12345"}})
    assert qualifier.verify_against_transcript(short, ["12345"]).phone is None


def test_invoke_llm_needs_a_configured_platform_llm_and_model():
    with patch("kairon.shared.crm.qualifier.LLMSecret") as secret:
        secret.objects.return_value.first.return_value = None
        with pytest.raises(AppException, match="not configured"):
            qualifier.invoke_llm("bot", "user", "x")
        secret.objects.return_value.first.return_value = MagicMock(models=["other/model"])
        with pytest.raises(AppException, match="not enabled"):
            qualifier.invoke_llm("bot", "user", "x")
        model = Utility.environment["crm"]["lead_analysis"]["model"]
        secret.objects.return_value.first.return_value = MagicMock(models=[model])
        with patch("kairon.shared.actions.utils.ActionUtility.run_pyscript",
                   return_value={"bot_response": {"formatted_response": "answer"}}) as run:
            assert qualifier.invoke_llm("bot", "user", "x") == "answer"
            assert run.call_args.kwargs["record"] is False
        with patch("kairon.shared.actions.utils.ActionUtility.run_pyscript", side_effect=KeyError("secret text")):
            with pytest.raises(AppException) as error:
                qualifier.invoke_llm("bot", "user", "x")
            assert "secret text" not in str(error.value)


def test_qualify_without_any_text_is_an_error():
    with pytest.raises(AppException, match="No conversation text"):
        qualifier.qualify("bot", "user", "criteria", [{"user": "", "bot": ""}])


def test_the_sender_signs_the_body_and_reports_the_status():
    with patch("kairon.shared.crm.lead_sender.requests.post", return_value=MagicMock(status_code=202)) as post:
        outcome = CRMLeadSender.send("http://crm/x", "secret", "site.example", "lead.qualified", "evt", {"a": 1})
    assert outcome == {"status_code": 202, "success": True}
    headers = post.call_args.kwargs["headers"]
    expected = CRMLeadSender.calculate_signature("secret", headers["X-Kairon-Timestamp"], post.call_args.kwargs["data"])
    assert headers["X-Kairon-Signature"] == f"sha256={expected}" and headers["Host"] == "site.example"


def test_the_sender_hides_the_cause_of_a_network_failure_and_can_skip_tls_verification():
    with patch("kairon.shared.crm.lead_sender.requests.post", side_effect=requests.ConnectionError("http://secret/")), \
            patch.dict(Utility.environment["crm"]["bench"], {"ssl_verify": False}):
        with pytest.raises(AppException) as error:
            CRMLeadSender.send("http://crm/x", "s", "site", "lead.qualified", "evt", {})
    assert "secret" not in str(error.value)


def test_events_validate_and_enqueue():
    with patch("kairon.shared.utils.Utility.request_event_server") as request:
        CRMLeadDispatchEvent().enqueue()
        CRMLeadPromptTestEvent("bot", "user", test_id="t1").enqueue()
        assert request.call_count == 2
    assert CRMLeadDispatchEvent().validate() is True
    with pytest.raises(AppException, match="test_id"):
        CRMLeadPromptTestEvent("bot", "user").validate()
    with patch("kairon.events.definitions.crm_lead_analysis.MongoProcessor.is_crm_enabled", return_value=False):
        with pytest.raises(AppException, match="not enabled"):
            CRMLeadAnalysisEvent("bot", "user").validate()


def test_registering_the_schedule_falls_back_to_create():
    with patch("kairon.shared.utils.Utility.request_event_server",
               side_effect=[AppException("no job"), None]) as request:
        CRMLeadDispatchEvent.register_schedule()
    assert [c.kwargs["method"] for c in request.call_args_list] == ["PUT", "POST"]


def test_the_cli_commands_call_the_events():
    with patch.object(cli, "CRMLeadDispatchEvent") as dispatch_event:
        cli.dispatch(None)
        cli.schedule(None)
    dispatch_event.return_value.execute.assert_called_once()
    dispatch_event.register_schedule.assert_called_once()
    with patch.object(cli, "CRMLeadAnalysisEvent") as analysis, patch.object(cli, "_start_watchdog") as watchdog:
        cli.run_analysis(argparse.Namespace(bot="b", user="u"))
    analysis.return_value.execute.assert_called_once()
    watchdog.return_value.cancel.assert_called_once()
    with patch.object(cli, "CRMLeadPromptTestEvent") as prompt_test:
        cli.run_prompt_test(argparse.Namespace(bot="b", user="u", test_id="t"))
    prompt_test.assert_called_once_with("b", "u", test_id="t")


def test_the_cli_parser_knows_every_action():
    parser = argparse.ArgumentParser()
    cli.add_subparser(parser.add_subparsers(), [])
    assert parser.parse_args(["crm_lead_analysis", "dispatch"]).func is cli.dispatch
    assert parser.parse_args(["crm_lead_analysis", "run", "b", "u"]).func is cli.run_analysis
    assert parser.parse_args(["crm_lead_analysis", "test", "b", "u", "t"]).test_id == "t"


def test_main_pyscript_failure_is_logged_by_type_only_when_not_recorded():
    from kairon.async_callback.utils import CallbackUtility
    with patch("kairon.async_callback.utils.logger") as log, \
            patch.object(CallbackUtility, "execute_main_pyscript", side_effect=RuntimeError("chat text")):
        quiet = CallbackUtility.main_pyscript_handler({"source_code": "x", "record": False}, None)
        loud = CallbackUtility.main_pyscript_handler({"source_code": "x"}, None)
    assert quiet["statusCode"] == loud["statusCode"] == 422
    assert all("chat text" not in str(call) for call in log.error.call_args_list)
    log.exception.assert_called_once()


def _record(**kwargs):
    from kairon.shared.crm.data_objects import CRMLeadAnalysisRecord
    return CRMLeadAnalysisRecord(bot="b", sender_id="s", **kwargs)


def _answer(**change):
    result = QualificationResult(**{**GOOD, **change})
    return result, result.lead_fields


def test_a_rejected_delivery_is_final_and_a_server_error_is_retried():
    from kairon.shared.crm.constants import LeadRecordStatus
    from kairon.shared.crm.processor import LeadAnalysisProcessor
    processor, stats = LeadAnalysisProcessor(), {"errors": 0, "dispatched": 0}
    with patch.object(LeadAnalysisProcessor, "_save"):
        rejected = _record()
        processor._record_delivery(rejected, "evt", {"status_code": 400, "success": False}, stats)
        assert rejected.status == LeadRecordStatus.failed_permanent.value and rejected.next_attempt_at is None
        retried = _record()
        processor._record_delivery(retried, "evt", {"status_code": 503, "success": False}, stats)
        assert retried.next_attempt_at and retried.status != LeadRecordStatus.failed_permanent.value


def test_delivery_without_a_webhook_secret_is_a_failure_not_a_crash():
    from kairon.shared.crm.processor import LeadAnalysisProcessor
    stats = {"errors": 0}
    record = _record(lead_fields={"email": "a@b.com"})
    with patch.object(LeadAnalysisProcessor, "_save"), patch.object(LeadAnalysisProcessor, "_require_lease"):
        LeadAnalysisProcessor()._dispatch("b", record, MagicMock(lead_webhook_secret=None), [], stats)
    assert record.last_error == "dispatch: AppException" and stats["errors"] == 1


def test_qualification_outcomes_below_a_lead_are_kept_without_delivery():
    from kairon.shared.crm.constants import LeadRecordStatus
    from kairon.shared.crm.processor import LeadAnalysisProcessor
    processor = LeadAnalysisProcessor()
    config, stats = MagicMock(min_confidence=0.5, version=1, prompt="p"), {"errors": 0, "qualified": 0}
    cases = ((_answer(qualifies_as_lead=False), LeadRecordStatus.unqualified),
             (_answer(lead_fields={"first_name": "Asha"}), LeadRecordStatus.needs_contact))
    for answer, expected in cases:
        record = _record()
        with patch("kairon.shared.crm.processor.qualify", return_value=answer), \
                patch.object(LeadAnalysisProcessor, "_save"), patch.object(LeadAnalysisProcessor, "_require_lease"), \
                patch.object(LeadAnalysisProcessor, "_dispatch") as dispatch:
            processor._qualify("b", record, config, MagicMock(), [{"user": "hi", "bot": ""}], stats)
        assert record.status == expected.value
        dispatch.assert_not_called()


def test_a_failed_analysis_is_recorded_for_retry_and_gives_up_after_the_last_attempt():
    from kairon.shared.crm.constants import LeadRecordStatus
    from kairon.shared.crm.processor import LeadAnalysisProcessor, lead_config
    processor, stats = LeadAnalysisProcessor(), {"errors": 0}
    with patch.object(LeadAnalysisProcessor, "_save"):
        record = _record()
        processor._fail(record, "LLM request failed: KeyError", stats, analysis=True)
        assert record.status == LeadRecordStatus.analysis_failed.value and record.next_attempt_at
        record.attempts = lead_config("max_attempts") - 1
        processor._fail(record, "again", stats)
        assert record.status == LeadRecordStatus.failed_permanent.value and record.next_attempt_at is None



def test_a_long_digit_run_is_masked_only_when_it_passes_the_card_checksum():
    assert "[REDACTED]" in qualifier.redact_sensitive("pay 4111111111111111 now")
    assert qualifier.redact_sensitive("ref 4111111111111112") == "ref 4111111111111112"
    assert qualifier.redact_sensitive("id a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5") == "id [REDACTED]"

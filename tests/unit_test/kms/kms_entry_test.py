import json
import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from google.api_core import exceptions as gexc
from loguru import logger
from mongoengine import connect
from pydantic import ValidationError as PydanticValidationError

os.environ["system_file"] = "./tests/testing_data/system.yaml"

from kairon.api.models import KmsEntryRequest, KmsEntryChangeRequest, KmsItemRequest
from kairon.exceptions import AppException
from kairon.shared.admin.data_objects import LLMSecret
from kairon.shared.kms.constants import KmsErrorCategory as C
from kairon.shared.kms.data_objects import KmsManager
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.kms.processor import KmsManagerProcessor as P
from kairon.shared.utils import Utility
from tests.unit_test.kms.helpers import World, audit_entries, GCP_KEY, GCP_KEY_2, AWS_KEY, AWS_ROLE, IDENTITY, IDENTITY_2


def _snapshot(bot):
    return KmsManager._get_collection().find_one({"bot": bot})


class TestEntryManagement:
    @pytest.fixture(autouse=True, scope="class")
    def setup(self):
        Utility.load_environment()
        connect(**Utility.mongoengine_connection(Utility.environment["database"]["url"]))
        pytest.e = World("e1")
        pytest.e.cleanup()
        pytest.e_bot, pytest.e_account = pytest.e.make_bot("main")
        pytest.e_bot2, _ = pytest.e.make_bot("second")
        yield
        pytest.e.cleanup()

    # ---- T-006: admin only ----
    def test_non_admin_is_rejected_for_every_action_and_nothing_changes(self):
        for user in (pytest.e.designer, pytest.e.stranger):
            for action in (
                lambda: P.create_entry(pytest.e_bot, user, "gcp", GCP_KEY, IDENTITY),
                lambda: P.change_setup(pytest.e_bot, user, customer_identity=IDENTITY_2),
                lambda: P.remove_entry(pytest.e_bot, user),
                lambda: P.put_item(pytest.e_bot, user, "openai", "api_key", "v"),
                lambda: P.delete_item(pytest.e_bot, user, "openai", "api_key"),
                lambda: P.view_entry(pytest.e_bot, user),
            ):
                with pytest.raises(AppException, match="Only a bot admin") as err:
                    action()
                assert not isinstance(err.value, CustomerKeyError)
        assert _snapshot(pytest.e_bot) is None

    # ---- T-007: no credential field ----
    @pytest.mark.parametrize(
        "field", ["access_key", "aws_secret_access_key", "private_key", "credentials_json", "service_account_json", "password", "token", "api_key"],
    )
    def test_request_with_a_credential_field_is_rejected(self, field):
        body = {"provider": "gcp", "key_identifier": GCP_KEY, "customer_identity": IDENTITY, field: "x"}
        with pytest.raises(PydanticValidationError, match="Credentials must not be sent"):
            KmsEntryRequest(**body)
        with pytest.raises(PydanticValidationError, match="Credentials must not be sent"):
            KmsEntryChangeRequest(**{field: "x"})
        assert _snapshot(pytest.e_bot) is None

    def test_unknown_request_field_is_rejected_and_item_request_is_strict(self):
        with pytest.raises(PydanticValidationError):
            KmsEntryRequest(provider="gcp", key_identifier=GCP_KEY, customer_identity=IDENTITY, bot="other")
        with pytest.raises(PydanticValidationError):
            KmsItemRequest(llm_type="openai", field="api_key", value="v", extra="x")

    # ---- T-008: providers ----
    @pytest.mark.parametrize("provider,key", [("gcp", GCP_KEY), ("aws", AWS_KEY)])
    def test_valid_provider_and_key(self, provider, key):
        P.validate_provider_and_key(provider, key)

    @pytest.mark.parametrize("provider", ["azure", "", "GCP", None])
    def test_other_provider_is_rejected_and_nothing_stored(self, provider):
        with pytest.raises(AppException, match="Unsupported provider") as err:
            P.create_entry(pytest.e_bot, pytest.e.owner, provider, GCP_KEY, IDENTITY)
        assert not isinstance(err.value, CustomerKeyError)
        assert _snapshot(pytest.e_bot) is None

    @pytest.mark.parametrize("provider,key", [("gcp", AWS_KEY), ("aws", GCP_KEY), ("gcp", "projects/p1"), ("gcp", "")])
    def test_wrong_key_format_is_rejected_and_nothing_stored(self, provider, key):
        with pytest.raises(AppException, match="does not match"):
            P.create_entry(pytest.e_bot, pytest.e.owner, provider, key, IDENTITY)
        assert _snapshot(pytest.e_bot) is None

    # ---- T-011: validate on save ----
    @pytest.mark.parametrize(
        "exc,category",
        [
            (gexc.PermissionDenied("x"), C.access_denied),
            (gexc.NotFound("x"), C.key_not_found),
            (gexc.FailedPrecondition("x"), C.key_disabled_or_deleted),
            (gexc.ServiceUnavailable("x"), C.provider_unreachable),
        ],
    )
    def test_failed_check_rejects_with_one_category_and_keeps_no_entry(self, kms_backend, exc, category):
        kms_backend.failure = exc
        with pytest.raises(CustomerKeyError) as err:
            P.create_entry(pytest.e_bot, pytest.e.owner, "gcp", GCP_KEY, IDENTITY)
        assert err.value.category == category
        assert _snapshot(pytest.e_bot) is None

    def test_passing_check_stores_and_probe_is_never_persisted_or_logged(self, kms_backend):
        sink = []
        handler = logger.add(lambda m: sink.append(str(m)), level="DEBUG")
        try:
            P.create_entry(pytest.e_bot, pytest.e.owner, "gcp", GCP_KEY, IDENTITY)
        finally:
            logger.remove(handler)
        assert kms_backend.calls == ["encrypt", "decrypt"]
        (probe,) = kms_backend.plaintexts
        stored = json.dumps(_snapshot(pytest.e_bot), default=str)
        audit = json.dumps([a.to_mongo().to_dict() for a in audit_entries(pytest.e_bot)], default=str)
        for text in (stored, audit, "".join(sink)):
            assert probe.hex() not in text and repr(probe) not in text and probe.decode("latin-1") not in text

    def test_two_saves_use_different_test_values(self, kms_backend):
        P.change_setup(pytest.e_bot, pytest.e.owner, customer_identity=IDENTITY_2)
        P.change_setup(pytest.e_bot, pytest.e.owner, customer_identity=IDENTITY)
        assert len(kms_backend.plaintexts) == 2 and kms_backend.plaintexts[0] != kms_backend.plaintexts[1]

    # ---- T-002 / R1: one per bot ----
    def test_entry_records_owning_account_and_fields(self):
        entry = P.get_entry(pytest.e_bot)
        assert entry.account == pytest.e_account and entry.status == "active"
        assert (entry.provider, entry.key_identifier, entry.customer_identity) == ("gcp", GCP_KEY, IDENTITY)
        assert entry.user == pytest.e.owner and entry.secrets == []

    def test_second_create_leaves_exactly_one_entry(self):
        with pytest.raises(AppException, match="already exists"):
            P.create_entry(pytest.e_bot, pytest.e.owner, "gcp", GCP_KEY, IDENTITY)
        assert KmsManager.objects(bot=pytest.e_bot).count() == 1

    def test_concurrent_creates_give_exactly_one_entry(self):
        bot, _ = pytest.e.make_bot("race")
        def attempt(_):
            try:
                P.create_entry(bot, pytest.e.owner, "gcp", GCP_KEY, IDENTITY)
                return "ok"
            except AppException:
                return "rejected"
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(attempt, range(8)))
        assert results.count("ok") == 1 and KmsManager.objects(bot=bot).count() == 1

    def test_account_holds_entries_for_several_bots(self):
        P.create_entry(pytest.e_bot2, pytest.e.owner, "aws", AWS_KEY, AWS_ROLE)
        assert KmsManager.objects(account=pytest.e_account, bot__in=[pytest.e_bot, pytest.e_bot2]).count() == 2

    def test_unknown_bot_and_blank_bot_are_rejected(self):
        with pytest.raises(AppException):
            P.create_entry("64b7f0f0f0f0f0f0f0f0f0f0", pytest.e.owner, "gcp", GCP_KEY, IDENTITY)
        with pytest.raises(AppException, match="Bot is required"):
            P.create_entry("  ", pytest.e.owner, "gcp", GCP_KEY, IDENTITY)

    # ---- T-018 view ----
    def test_view_shows_setup_and_items_without_ciphertext_or_plaintext(self):
        P.put_item(pytest.e_bot, pytest.e.owner, "openai", "api_key", "view-plain-1")
        P.put_item(pytest.e_bot, pytest.e.owner, "openai", "token", "view-plain-2")
        raw_cipher = [i["ciphertext"] for i in _snapshot(pytest.e_bot)["secrets"]]
        original = Utility.environment.get("customer_kms")
        Utility.environment["customer_kms"] = {
            "kairon_gcp_service_account": "kairon@kairon-prod.iam.gserviceaccount.com",
            "kairon_aws_principal": "arn:aws:iam::999999999999:role/kairon",
        }
        try:
            view = P.view_entry(pytest.e_bot, pytest.e.owner)
            other = P.view_entry(pytest.e_bot2, pytest.e.owner)
        finally:
            Utility.environment["customer_kms"] = original
        assert (view["provider"], view["key_identifier"], view["customer_identity"]) == ("gcp", GCP_KEY, IDENTITY)
        assert view["kairon_identity"] == "kairon@kairon-prod.iam.gserviceaccount.com"
        assert other["kairon_identity"] == "arn:aws:iam::999999999999:role/kairon"
        assert sorted((i["llm_type"], i["field"]) for i in view["secrets"]) == [("openai", "api_key"), ("openai", "token")]
        assert all("updated_on" in i for i in view["secrets"])
        text = json.dumps(view, default=str)
        assert "view-plain" not in text and not any(c in text for c in raw_cipher) and "ciphertext" not in text
        P.delete_item(pytest.e_bot, pytest.e.owner, "openai", "api_key")
        P.delete_item(pytest.e_bot, pytest.e.owner, "openai", "token")

    def test_view_without_an_entry_lists_identities(self):
        bot, _ = pytest.e.make_bot("empty")
        view = P.view_entry(bot, pytest.e.owner)
        assert view["configured"] is False and set(view["kairon_identities"]) == {"gcp", "aws"}

    # ---- T-016 change rules ----
    def test_with_items_identity_only_change_is_accepted(self, kms_backend):
        P.put_item(pytest.e_bot, pytest.e.owner, "openai", "api_key", "keep-me")
        kms_backend.calls.clear()
        entry = P.change_setup(pytest.e_bot, pytest.e.owner, customer_identity=IDENTITY_2)
        assert entry.customer_identity == IDENTITY_2 and kms_backend.calls == ["encrypt", "decrypt"]

    def test_with_items_a_failed_check_keeps_the_previous_setup(self, kms_backend):
        kms_backend.failure = gexc.PermissionDenied("x")
        with pytest.raises(CustomerKeyError):
            P.change_setup(pytest.e_bot, pytest.e.owner, customer_identity="third@x.iam.gserviceaccount.com")
        kms_backend.failure = None
        assert P.get_entry(pytest.e_bot).customer_identity == IDENTITY_2

    @pytest.mark.parametrize("change", [{"key_identifier": GCP_KEY_2}, {"provider": "aws", "key_identifier": AWS_KEY}])
    def test_with_items_provider_or_key_change_is_rejected_with_the_count(self, change):
        before = _snapshot(pytest.e_bot)
        with pytest.raises(AppException, match=r"while 1 secret item\(s\)") as err:
            P.change_setup(pytest.e_bot, pytest.e.owner, **change)
        assert not isinstance(err.value, CustomerKeyError)
        assert _snapshot(pytest.e_bot) == before

    def test_without_items_provider_and_key_may_change(self):
        P.delete_item(pytest.e_bot, pytest.e.owner, "openai", "api_key")
        entry = P.change_setup(pytest.e_bot, pytest.e.owner, key_identifier=GCP_KEY_2)
        assert entry.key_identifier == GCP_KEY_2
        P.change_setup(pytest.e_bot, pytest.e.owner, key_identifier=GCP_KEY, customer_identity=IDENTITY)

    # ---- T-010 audit ----
    def test_entry_actions_are_audited_once_each_with_account_bot_user(self):
        entries = [a for a in audit_entries(pytest.e_bot) if a.data["event"].startswith("entry_")]
        events = sorted(a.data["event"] for a in entries)
        assert events.count("entry_created") == 1
        assert events.count("entry_changed") == 5  # two change tests above, then identity, then key, then restore
        for a in entries:
            keys = {x["key"]: x["value"] for x in a.attributes}
            assert keys["bot"] == pytest.e_bot and keys["account"] == pytest.e_account
            assert a.user == pytest.e.owner and a.data["account"] == pytest.e_account

    # ---- T-017 removal ----
    def test_removal_erases_every_ciphertext_and_leaves_only_a_marker(self):
        P.put_item(pytest.e_bot, pytest.e.owner, "openai", "api_key", "erase-1")
        P.put_item(pytest.e_bot, pytest.e.owner, "anthropic", "api_key", "erase-2")
        ciphers = [i["ciphertext"] for i in _snapshot(pytest.e_bot)["secrets"]]
        assert len(ciphers) == 2
        P.remove_entry(pytest.e_bot, pytest.e.owner)
        dump = json.dumps(list(KmsManager._get_collection().find({"bot": pytest.e_bot})), default=str)
        assert not any(c in dump for c in ciphers)
        marker = _snapshot(pytest.e_bot)
        assert marker["status"] == "deleted" and marker["secrets"] == []
        assert P.get_entry(pytest.e_bot) is None
        assert [a.data["event"] for a in audit_entries(pytest.e_bot)].count("entry_removed") == 1

    def test_setting_up_again_gives_an_active_entry_with_no_items(self):
        entry = P.create_entry(pytest.e_bot, pytest.e.owner, "aws", AWS_KEY, AWS_ROLE)
        assert entry.status == "active" and entry.secrets == [] and entry.provider == "aws"
        assert KmsManager.objects(bot=pytest.e_bot).count() == 1

    def test_removal_without_an_entry_is_rejected(self):
        bot, _ = pytest.e.make_bot("none")
        with pytest.raises(AppException, match="No key setup"):
            P.remove_entry(bot, pytest.e.owner)

    # ---- T-009 existing LLM records unchanged ----
    def test_existing_llm_records_gain_no_field_and_store_identically(self):
        assert set(LLMSecret._fields) == {
            "id", "llm_type", "api_key", "models", "api_base_url", "api_version", "project", "location",
            "token", "bot", "user", "timestamp",
        }
        def save_and_dump():
            LLMSecret.objects(bot=pytest.e_bot, llm_type="record-test").delete()
            LLMSecret(llm_type="record-test", api_key="rec-key", models=["m"], bot=pytest.e_bot, user="u@x.com").save()
            doc = LLMSecret._get_collection().find_one({"bot": pytest.e_bot, "llm_type": "record-test"})
            for k in ("_id", "api_key", "timestamp"):
                doc.pop(k)
            return doc, Utility.decrypt_message(
                LLMSecret.objects(bot=pytest.e_bot, llm_type="record-test").get().api_key
            )
        with_entry = save_and_dump()
        P.remove_entry(pytest.e_bot, pytest.e.owner)
        without_entry = save_and_dump()
        assert with_entry == without_entry and with_entry[1] == "rec-key"
        LLMSecret.objects(bot=pytest.e_bot).delete()

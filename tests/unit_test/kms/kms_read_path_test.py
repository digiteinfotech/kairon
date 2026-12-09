import json
import os
from unittest import mock

import pytest
from google.api_core import exceptions as gexc
from mongoengine import connect

os.environ["system_file"] = "./tests/testing_data/system.yaml"

from kairon.exceptions import AppException
from kairon.shared.actions.exception import ActionFailure
from kairon.shared.admin.constants import BotSecretType
from kairon.shared.admin.data_objects import LLMSecret, BotSecrets
from kairon.shared.admin.processor import Sysadmin
from kairon.shared.kms import envelope
from kairon.shared.kms.constants import KmsErrorCategory as C
from kairon.shared.kms.data_objects import KmsManager
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.kms.processor import KmsManagerProcessor as P
from kairon.shared.utils import Utility
from tests.unit_test.kms.helpers import World, GCP_KEY, IDENTITY

ITEM_KEY = "sk-from-the-customer-kms"
RECORD_KEY = "sk-from-the-existing-record"


def _record(bot, llm_type="openai", key=RECORD_KEY, **extra):
    fields = dict(llm_type=llm_type, api_key=key, models=["gpt-4", "gpt-4o"], api_base_url="https://api.example/v1",
                  api_version="2024-01", user="rp@example.com")
    fields.update(extra)
    if bot:
        fields["bot"] = bot
    return LLMSecret(**fields).save()


class TestReadPath:
    @pytest.fixture(autouse=True, scope="class")
    def setup(self):
        Utility.load_environment()
        connect(**Utility.mongoengine_connection(Utility.environment["database"]["url"]))
        pytest.r = World("r1")
        pytest.r.cleanup()
        pytest.r_bot, _ = pytest.r.make_bot("with-entry")
        pytest.r_plain, _ = pytest.r.make_bot("without-entry")
        LLMSecret.objects(user="rp@example.com").delete()
        BotSecrets.objects(bot__in=[pytest.r_bot, pytest.r_plain]).delete()
        _record(pytest.r_bot)
        _record(pytest.r_plain)
        yield
        LLMSecret.objects(user="rp@example.com").delete()
        BotSecrets.objects(bot__in=[pytest.r_bot, pytest.r_plain]).delete()
        pytest.r.cleanup()

    def expected_from_record(self, bot):
        """What a bot without any entry gets, i.e. today's behavior."""
        return Sysadmin.get_llm_secret("openai", bot)

    # ---- T-028 / R6: bots without an active entry ----
    def test_bot_without_an_entry_reads_as_today_with_no_kms_call(self, kms_backend):
        assert Sysadmin.get_llm_secret("openai", pytest.r_plain) == {
            "api_key": RECORD_KEY, "api_version": "2024-01", "api_base_url": "https://api.example/v1",
        }
        assert kms_backend.calls == []

    # ---- T-030 read order with merge ----
    def test_item_value_is_returned_and_other_settings_come_from_the_record(self, kms_backend):
        today = self.expected_from_record(pytest.r_bot)
        P.create_entry(pytest.r_bot, pytest.r.owner, "gcp", GCP_KEY, IDENTITY)
        P.put_item(pytest.r_bot, pytest.r.owner, "openai", "api_key", ITEM_KEY)
        kms_backend.calls.clear()
        result = Sysadmin.get_llm_secret("openai", pytest.r_bot)
        assert result["api_key"] == ITEM_KEY and ITEM_KEY != RECORD_KEY
        assert {k: v for k, v in result.items() if k != "api_key"} == {k: v for k, v in today.items() if k != "api_key"}
        assert result["api_version"] == "2024-01" and result["api_base_url"] == "https://api.example/v1"
        assert kms_backend.calls == ["decrypt"]

    def test_a_field_with_no_item_is_read_from_the_existing_record(self):
        P.delete_item(pytest.r_bot, pytest.r.owner, "openai", "api_key")
        P.put_item(pytest.r_bot, pytest.r.owner, "openai", "token", "only-a-token-item")
        assert Sysadmin.get_llm_secret("openai", pytest.r_bot)["api_key"] == RECORD_KEY
        P.delete_item(pytest.r_bot, pytest.r.owner, "openai", "token")
        P.put_item(pytest.r_bot, pytest.r.owner, "openai", "api_key", ITEM_KEY)

    def test_entry_without_an_item_for_the_llm_type_reads_as_today(self, kms_backend):
        _record(pytest.r_bot, llm_type="anthropic", key="anthropic-record-key")
        kms_backend.calls.clear()
        assert Sysadmin.get_llm_secret("anthropic", pytest.r_bot)["api_key"] == "anthropic-record-key"
        assert kms_backend.calls == []

    def test_platform_default_record_supplies_the_settings_when_the_bot_has_none(self, kms_backend):
        LLMSecret(llm_type="gemini", api_key="platform-default", models=["g1"], api_version="v9", user="rp@example.com").save()
        P.put_item(pytest.r_bot, pytest.r.owner, "gemini", "api_key", "customer-gemini")
        result = Sysadmin.get_llm_secret("gemini", pytest.r_bot)
        assert result["api_key"] == "customer-gemini" and result["api_version"] == "v9"
        P.delete_item(pytest.r_bot, pytest.r.owner, "gemini", "api_key")
        assert Sysadmin.get_llm_secret("gemini", pytest.r_bot)["api_key"] == "platform-default"

    # ---- T-031 item but no record ----
    def test_item_without_any_existing_record_fails_with_a_plain_error_and_returns_nothing(self):
        P.put_item(pytest.r_bot, pytest.r.owner, "norecord", "api_key", "orphan-item")
        with pytest.raises(AppException, match="not configured") as err:
            Sysadmin.get_llm_secret("norecord", pytest.r_bot)
        assert not isinstance(err.value, CustomerKeyError)
        assert not any(c.value in str(err.value) for c in C)
        P.delete_item(pytest.r_bot, pytest.r.owner, "norecord", "api_key")

    # ---- T-032 / T-037 fail closed ----
    @pytest.mark.parametrize(
        "exc,category",
        [(gexc.ServiceUnavailable("x"), C.provider_unreachable), (gexc.PermissionDenied("x"), C.access_denied),
         (gexc.FailedPrecondition("x"), C.key_disabled_or_deleted), (gexc.NotFound("x"), C.key_not_found)],
    )
    def test_kms_failure_fails_the_read_and_never_returns_the_record_value(self, kms_backend, exc, category):
        kms_backend.failure = exc
        with pytest.raises(CustomerKeyError) as err:
            Sysadmin.get_llm_secret("openai", pytest.r_bot)
        assert err.value.category == category
        assert RECORD_KEY not in str(err.value) and ITEM_KEY not in str(err.value)

    def test_earlier_plaintext_is_not_reused_after_a_failure(self, kms_backend):
        assert Sysadmin.get_llm_secret("openai", pytest.r_bot)["api_key"] == ITEM_KEY
        kms_backend.failure = gexc.PermissionDenied("revoked")
        with pytest.raises(CustomerKeyError):
            Sysadmin.get_llm_secret("openai", pytest.r_bot)

    # ---- T-033 scope ----
    def test_no_bot_llm_secret_is_read_as_today_with_no_kms_call(self, kms_backend):
        LLMSecret(llm_type="platform-only", api_key="pf", models=["m"], user="rp@example.com").save()
        kms_backend.calls.clear()
        assert Sysadmin.get_llm_secret("platform-only", None)["api_key"] == "pf"
        assert Sysadmin.get_llm_secret("platform-only", pytest.r_plain)["api_key"] == "pf"
        assert kms_backend.calls == []

    def test_bot_secrets_are_read_and_saved_as_today_with_no_kms_call(self, kms_backend):
        BotSecrets(secret_type=BotSecretType.gpt_key.value, value="bot-secret", bot=pytest.r_bot, user="u").save()
        kms_backend.calls.clear()
        assert Sysadmin.get_bot_secret(pytest.r_bot, BotSecretType.gpt_key.value) == "bot-secret"
        assert kms_backend.calls == []

    def test_an_entry_cannot_be_created_without_a_bot(self):
        for bot in ("", "  ", None):
            with pytest.raises(AppException, match="Bot is required"):
                P.create_entry(bot, pytest.r.owner, "gcp", GCP_KEY, IDENTITY)
        with pytest.raises(Exception):
            KmsManager(account=1, provider="gcp", key_identifier=GCP_KEY, customer_identity=IDENTITY, user="u").validate()

    # ---- T-034 / T-035 / T-036 consumers ----
    def test_action_execution_receives_the_value_from_the_read_order(self):
        from kairon.shared.actions.utils import ActionUtility

        captured = {}
        plugin = mock.Mock()
        plugin.execute.side_effect = lambda key, prompt: captured.update(key=key) or {"choices": []}
        with mock.patch("kairon.shared.actions.utils.PluginFactory.get_instance", return_value=plugin), \
                mock.patch("kairon.shared.actions.utils.Utility.retrieve_gpt_response", return_value="ok"), \
                mock.patch("builtins.open", mock.mock_open(read_data="prompt")):
            ActionUtility.trigger_rephrase(pytest.r_bot, "openai", "hello")
        assert captured["key"] == ITEM_KEY

    def test_llm_calls_use_the_value_from_the_read_order(self):
        from kairon.shared.llm.processor import LLMProcessor

        with mock.patch("kairon.shared.llm.processor.get_encoding"):
            processor = LLMProcessor(pytest.r_bot, "openai")
        assert processor.llm_secret["api_key"] == ITEM_KEY and processor.llm_secret_embedding["api_key"] == ITEM_KEY

    def test_model_checks_use_the_models_of_the_existing_record_and_the_key_of_the_read_order(self):
        Sysadmin.check_llm_model_exists("gpt-4", "openai", pytest.r_bot)
        with pytest.raises((ActionFailure, AppException)):
            Sysadmin.check_llm_model_exists("not-a-model", "openai", pytest.r_bot)
        assert Sysadmin.get_llm_secret("openai", pytest.r_bot)["api_key"] == ITEM_KEY

    def test_every_consumer_reads_through_get_llm_secret(self):
        import re
        offenders = []
        for root, _, files in os.walk("kairon"):
            for name in files:
                if name.endswith(".py"):
                    src = open(os.path.join(root, name)).read()
                    if re.search(r"decrypt_message\([^)]*\.api_key", src) and "shared/kms" not in root:
                        offenders.append(os.path.join(root, name))
        # get_llm_secret itself, and the platform-default openrouter lookup (no bot, so no entry applies)
        assert sorted(offenders) == ["kairon/shared/admin/processor.py", "kairon/shared/pyscript/callback_pyscript_utils.py"]

    def test_no_consumer_returns_ciphertext_as_the_secret(self):
        ciphertexts = [i["ciphertext"] for i in KmsManager._get_collection().find_one({"bot": pytest.r_bot})["secrets"]]
        result = Sysadmin.get_llm_secret("openai", pytest.r_bot)
        assert not any(c in json.dumps(result) for c in ciphertexts)
        assert result["api_key"] == ITEM_KEY

    # ---- T-038 unaffected operations ----
    def test_operations_not_needing_the_secret_succeed_during_a_failure(self, kms_backend):
        kms_backend.failure = gexc.ServiceUnavailable("x")
        assert Sysadmin.get_llm_secret("anthropic", pytest.r_bot)["api_key"] == "anthropic-record-key"
        assert Sysadmin.get_llm_secret("openai", pytest.r_plain)["api_key"] == RECORD_KEY
        assert Sysadmin.get_bot_secret(pytest.r_bot, BotSecretType.gpt_key.value) == "bot-secret"
        Sysadmin.check_llm_model_exists("gpt-4", "openai", pytest.r_bot)
        view = P.view_entry(pytest.r_bot, pytest.r.owner)
        assert view["configured"] is True and "ciphertext" not in json.dumps(view, default=str)

    # ---- removal verified together with the read path (kms-manager R7) ----
    def test_after_removal_reads_return_the_values_from_the_existing_record(self, kms_backend):
        P.remove_entry(pytest.r_bot, pytest.r.owner)
        kms_backend.calls.clear()
        assert Sysadmin.get_llm_secret("openai", pytest.r_bot)["api_key"] == RECORD_KEY
        assert kms_backend.calls == []
        assert Utility.decrypt_message(LLMSecret.objects(bot=pytest.r_bot, llm_type="openai").get().api_key) == RECORD_KEY

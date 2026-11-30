import os
from unittest import mock

import pytest
from google.api_core import exceptions as gexc
from mongoengine import connect

os.environ["system_file"] = "./tests/testing_data/system.yaml"

from kairon.exceptions import AppException
from kairon.idp.data_objects import IdpConfig
from kairon.shared.account.data_objects import Account, User
from kairon.shared.admin.data_objects import LLMSecret, BotSecrets
from kairon.shared.kms import secret_values
from kairon.shared.kms.constants import KmsErrorCategory as C
from kairon.shared.kms.data_objects import CustomerKmsConfig
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.kms.processor import CustomerKmsProcessor
from kairon.shared.utils import Utility

GCP_KEY = "projects/p1/locations/global/keyRings/ring1/cryptoKeys/key1"
GCP_KEY_2 = "projects/p1/locations/global/keyRings/ring1/cryptoKeys/key2"
AWS_KEY = "arn:aws:kms:us-east-1:123456789012:key/1234abcd-12ab-34cd-56ef-1234567890ab"
IDENTITY = "kairon-access@customer-project.iam.gserviceaccount.com"
IDENTITY_2 = "second@customer-project.iam.gserviceaccount.com"
OWNER = "w6_owner@example.com"
STRANGER = "w6_stranger@example.com"


def _llm_dependent(config, user=OWNER):
    value = f"{secret_values.PREFIX}${config.id}${secret_values.key_fingerprint(config)}$QUJD"
    LLMSecret._get_collection().insert_one(
        {"llm_type": "openai", "api_key": value, "models": ["m"], "user": user}
    )


class TestWave6:
    @pytest.fixture(autouse=True, scope="class")
    def setup(self):
        Utility.load_environment()
        connect(**Utility.mongoengine_connection(Utility.environment["database"]["url"]))
        emails = [OWNER, STRANGER]
        Account.objects(user__in=emails).delete()
        User.objects(email__in=emails).delete()
        pytest.w6_acc = Account(name="w6", user=OWNER).save().id
        pytest.w6_other = Account(name="w6-o", user=STRANGER).save().id
        User(email=OWNER, first_name="f", last_name="l", password="p", account=pytest.w6_acc, user=OWNER).save()
        CustomerKmsConfig.objects(account__in=[pytest.w6_acc, pytest.w6_other]).delete()
        LLMSecret.objects(user__in=emails).delete()
        yield
        CustomerKmsConfig.objects(account__in=[pytest.w6_acc, pytest.w6_other]).delete()
        LLMSecret.objects(user__in=emails).delete()
        User.objects(email__in=emails).delete()
        Account.objects(user__in=emails).delete()

    def _cfg(self):
        return CustomerKmsProcessor.get_config(pytest.w6_acc)

    # ---- T-020 (runs first, before any configuration exists) ----
    def test_enabling_a_configuration_changes_no_stored_secret(self):
        legacy_llm = Utility.encrypt_message("legacy-llm-key")
        LLMSecret._get_collection().insert_one(
            {"llm_type": "openai", "api_key": legacy_llm, "models": ["m"], "user": OWNER}
        )
        BotSecrets(secret_type="gpt_key", value="bot-secret", bot="b1", user=OWNER).save()
        collections = [LLMSecret, BotSecrets, IdpConfig]
        before = {c.__name__: sorted(map(str, c._get_collection().find())) for c in collections}
        CustomerKmsProcessor.create_config(pytest.w6_acc, OWNER, "gcp", GCP_KEY, IDENTITY)
        after = {c.__name__: sorted(map(str, c._get_collection().find())) for c in collections}
        assert before == after
        BotSecrets.objects(bot="b1").delete()

    def test_mixed_account_each_value_reads_by_its_own_scheme(self, kms_backend):
        legacy = Utility.encrypt_message("old-value")
        customer = secret_values.write(pytest.w6_acc, "new-value")
        assert not secret_values.is_customer_key_value(legacy)
        assert secret_values.is_customer_key_value(customer)
        kms_backend.calls.clear()
        assert secret_values.read(pytest.w6_acc, legacy) == "old-value"
        assert kms_backend.calls == []
        assert secret_values.read(pytest.w6_acc, customer) == "new-value"
        assert kms_backend.calls == ["decrypt"]

    # ---- T-017 ----
    @pytest.mark.parametrize(
        "exc,category",
        [
            (gexc.ServiceUnavailable("x"), C.provider_unreachable),
            (gexc.PermissionDenied("x"), C.access_denied),
            (gexc.FailedPrecondition("x"), C.key_disabled_or_deleted),
            (gexc.NotFound("x"), C.key_not_found),
        ],
    )
    def test_operations_needing_the_secret_fail_with_one_category(self, kms_backend, exc, category):
        value = secret_values.write(pytest.w6_acc, "needs-kms")
        kms_backend.failure = exc
        with pytest.raises(CustomerKeyError) as read_err:
            secret_values.read(pytest.w6_acc, value)
        with pytest.raises(CustomerKeyError) as write_err:
            secret_values.write(pytest.w6_acc, "needs-kms")
        assert read_err.value.category == write_err.value.category == category
        assert "needs-kms" not in str(read_err.value) + str(write_err.value)

    def test_no_legacy_fallback_and_no_reuse_of_earlier_plaintext(self, kms_backend):
        value = secret_values.write(pytest.w6_acc, "earlier")
        assert secret_values.read(pytest.w6_acc, value) == "earlier"
        kms_backend.failure = gexc.ServiceUnavailable("x")
        with mock.patch.object(Utility, "decrypt_message", side_effect=AssertionError("legacy fallback")), \
                mock.patch.object(Utility, "encrypt_message", side_effect=AssertionError("legacy fallback")):
            with pytest.raises(CustomerKeyError):
                secret_values.read(pytest.w6_acc, value)
            with pytest.raises(CustomerKeyError):
                secret_values.write(pytest.w6_acc, "new")

    def test_after_revocation_every_later_use_fails(self, kms_backend):
        value = secret_values.write(pytest.w6_acc, "revoke-me")
        kms_backend.failure = gexc.PermissionDenied("revoked")
        for _ in range(3):
            with pytest.raises(CustomerKeyError) as err:
                secret_values.read(pytest.w6_acc, value)
            assert err.value.category == C.access_denied

    def test_operations_not_needing_the_secret_still_succeed(self, kms_backend):
        legacy = Utility.encrypt_message("still-readable")
        kms_backend.failure = gexc.ServiceUnavailable("x")
        assert secret_values.read(pytest.w6_acc, legacy) == "still-readable"
        assert CustomerKmsProcessor.view_config(pytest.w6_acc)["configured"] is True
        assert secret_values.write(pytest.w6_other, "other-account") is not None

    # ---- T-018 ----
    def test_without_dependents_provider_and_key_may_change(self):
        config = CustomerKmsProcessor.change_config(pytest.w6_acc, OWNER, key_identifier=GCP_KEY_2)
        assert config.key_identifier == GCP_KEY_2
        CustomerKmsProcessor.change_config(pytest.w6_acc, OWNER, key_identifier=GCP_KEY)

    def test_with_dependents_identity_only_change_is_accepted(self, kms_backend):
        _llm_dependent(self._cfg())
        kms_backend.calls.clear()
        config = CustomerKmsProcessor.change_config(pytest.w6_acc, OWNER, customer_identity=IDENTITY_2)
        assert config.customer_identity == IDENTITY_2
        assert kms_backend.calls == ["encrypt", "decrypt"]  # the save check ran

    def test_with_dependents_identity_change_still_needs_the_check_to_pass(self, kms_backend):
        kms_backend.failure = gexc.PermissionDenied("x")
        with pytest.raises(CustomerKeyError):
            CustomerKmsProcessor.change_config(pytest.w6_acc, OWNER, customer_identity="third@x.iam.gserviceaccount.com")
        kms_backend.failure = None
        assert self._cfg().customer_identity == IDENTITY_2

    @pytest.mark.parametrize("change", [{"key_identifier": GCP_KEY_2}, {"provider": "aws", "key_identifier": AWS_KEY}])
    def test_with_dependents_provider_or_key_change_is_rejected_with_count(self, change):
        with pytest.raises(AppException, match=r"while 1 secret\(s\)"):
            CustomerKmsProcessor.change_config(pytest.w6_acc, OWNER, **change)
        config = self._cfg()
        assert (config.provider, config.key_identifier) == ("gcp", GCP_KEY)

    # ---- T-019 ----
    def test_non_admin_cannot_start_removal(self):
        with pytest.raises(AppException, match="Only an admin"):
            CustomerKmsProcessor.remove_config(pytest.w6_acc, STRANGER)
        assert self._cfg().state == "active"

    def test_removal_with_dependents_enters_draining_and_states_count(self):
        result = CustomerKmsProcessor.remove_config(pytest.w6_acc, OWNER)
        assert result == {"state": "draining", "dependent_secrets": 1}
        assert self._cfg().state == "draining"
        assert CustomerKmsProcessor.remove_config(pytest.w6_acc, OWNER)["state"] == "draining"

    def test_not_removed_while_dependents_remain(self):
        assert CustomerKmsProcessor.finish_removal_if_drained(pytest.w6_acc) is False
        assert self._cfg() is not None

    def test_draining_completes_when_count_reaches_zero(self):
        LLMSecret._get_collection().delete_many({"user": OWNER})
        assert CustomerKmsProcessor.finish_removal_if_drained(pytest.w6_acc) is True
        assert self._cfg() is None
        assert CustomerKmsProcessor.finish_removal_if_drained(pytest.w6_acc) is False

    def test_removal_with_no_dependents_removes_immediately(self):
        CustomerKmsProcessor.create_config(pytest.w6_acc, OWNER, "gcp", GCP_KEY, IDENTITY)
        assert CustomerKmsProcessor.remove_config(pytest.w6_acc, OWNER) == {"state": "removed", "dependent_secrets": 0}
        assert self._cfg() is None

    # ---- T-021 ----
    def test_other_encryptions_stay_legacy_with_and_without_configuration(self, kms_backend):
        from kairon.shared.auth import Authentication
        from kairon.shared.data.customer_order_processor import CustomerOrderProcessor

        def exercise():
            sender = CustomerOrderProcessor._encrypt("919999999999")
            assert CustomerOrderProcessor._decrypt(sender) == "919999999999"
            claims = Authentication.encrypt_token_claims({"sub": "u@x.com", "bot": "b"})
            assert Authentication.decrypt_token_claims(claims["sub"]) == {"sub": "u@x.com", "bot": "b"}
            identifier = Utility.encrypt_message("order-123")
            assert Utility.decrypt_message(identifier) == "order-123"
            for stored in (sender, claims["sub"], identifier):
                assert not secret_values.is_customer_key_value(stored)

        exercise()
        CustomerKmsProcessor.create_config(pytest.w6_acc, OWNER, "gcp", GCP_KEY, IDENTITY)
        kms_backend.calls.clear()
        exercise()
        assert kms_backend.calls == []

    @pytest.mark.parametrize(
        "path",
        [
            "kairon/shared/data/customer_order_processor.py",
            "kairon/shared/auth.py",
            "kairon/actions/definitions/store_page.py",
        ],
    )
    def test_legacy_only_modules_do_not_use_the_customer_key_path(self, path):
        source = open(path).read()
        assert "shared.kms" not in source and "customer_key" not in source
        assert "Utility.encrypt_message" in source

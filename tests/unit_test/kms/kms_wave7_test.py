import json
import os

import pytest
from google.api_core import exceptions as gexc
from loguru import logger
from mongoengine import connect

os.environ["system_file"] = "./tests/testing_data/system.yaml"

from kairon.exceptions import AppException
from kairon.idp.data_objects import IdpConfig
from kairon.shared.account.data_objects import Account, User
from kairon.shared.admin.data_objects import LLMSecret
from kairon.shared.data.audit.data_objects import AuditLogData
from kairon.shared.kms import secret_values, dependents
from kairon.shared.kms.constants import KmsErrorCategory as C
from kairon.shared.kms.data_objects import CustomerKmsConfig
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.kms.migration import SecretMigration
from kairon.shared.kms.processor import CustomerKmsProcessor
from kairon.shared.utils import Utility

GCP_KEY = "projects/p1/locations/global/keyRings/ring1/cryptoKeys/key1"
GCP_KEY_2 = "projects/p1/locations/global/keyRings/ring1/cryptoKeys/key2"
IDENTITY = "kairon-access@customer-project.iam.gserviceaccount.com"
IDENTITY_2 = "second@customer-project.iam.gserviceaccount.com"
OWNER = "w7_owner@example.com"
STRANGER = "w7_stranger@example.com"
PLAINTEXT = "w7-plaintext-secret-7c1d"


class TestWave7:
    @pytest.fixture(autouse=True, scope="class")
    def setup(self):
        Utility.load_environment()
        connect(**Utility.mongoengine_connection(Utility.environment["database"]["url"]))
        emails = [OWNER, STRANGER]
        Account.objects(user__in=emails).delete()
        User.objects(email__in=emails).delete()
        pytest.w7 = Account(name="w7", user=OWNER).save().id
        pytest.w7_other = Account(name="w7-o", user=STRANGER).save().id
        User(email=OWNER, first_name="f", last_name="l", password="p", account=pytest.w7, user=OWNER).save()
        CustomerKmsConfig.objects(account__in=[pytest.w7, pytest.w7_other]).delete()
        LLMSecret.objects(user__in=emails).delete()
        IdpConfig.objects(user__in=emails).delete()
        yield
        CustomerKmsConfig.objects(account__in=[pytest.w7, pytest.w7_other]).delete()
        LLMSecret.objects(user__in=emails).delete()
        IdpConfig.objects(user__in=emails).delete()
        User.objects(email__in=emails).delete()
        Account.objects(user__in=emails).delete()

    def _cfg(self):
        return CustomerKmsProcessor.get_config(pytest.w7)

    def _snapshot(self):
        return {
            c.__name__: sorted(map(str, c._get_collection().find({"user": {"$in": [OWNER, STRANGER]}})))
            for c in (LLMSecret, IdpConfig)
        }

    # ---- T-022 ----
    def test_identity_only_change_keeps_existing_values_readable(self):
        CustomerKmsProcessor.create_config(pytest.w7, OWNER, "gcp", GCP_KEY, IDENTITY)
        value = secret_values.write(pytest.w7, PLAINTEXT)
        CustomerKmsProcessor.change_config(pytest.w7, OWNER, customer_identity=IDENTITY_2)
        assert secret_values.read(pytest.w7, value) == PLAINTEXT

    def test_value_of_a_removed_configuration_fails_with_configuration_mismatch(self):
        value = secret_values.write(pytest.w7, PLAINTEXT)
        CustomerKmsProcessor.remove_config(pytest.w7, OWNER)
        assert self._cfg() is None
        with pytest.raises(CustomerKeyError) as err:
            secret_values.read(pytest.w7, value)
        assert err.value.category == C.configuration_mismatch
        CustomerKmsProcessor.create_config(pytest.w7, OWNER, "gcp", GCP_KEY, IDENTITY)
        with pytest.raises(CustomerKeyError) as err:  # a re-created configuration is a new one
            secret_values.read(pytest.w7, value)
        assert err.value.category == C.configuration_mismatch
        assert PLAINTEXT not in str(err.value)

    def test_value_under_a_different_key_fails_with_configuration_mismatch(self):
        value = secret_values.write(pytest.w7, PLAINTEXT)
        # bypass the change guard to simulate the configuration now naming another key
        CustomerKmsConfig.objects(account=pytest.w7).update(set__key_identifier=GCP_KEY_2)
        with pytest.raises(CustomerKeyError) as err:
            secret_values.read(pytest.w7, value)
        assert err.value.category == C.configuration_mismatch
        CustomerKmsConfig.objects(account=pytest.w7).update(set__key_identifier=GCP_KEY)
        assert secret_values.read(pytest.w7, value) == PLAINTEXT

    # ---- T-023 ----
    def test_plaintext_hygiene_across_logs_audit_and_errors(self, kms_backend):
        sink = []
        handler = logger.add(lambda m: sink.append(str(m)), level="DEBUG")
        try:
            CustomerKmsProcessor.change_config(pytest.w7, OWNER, customer_identity=IDENTITY)
            value = secret_values.write(pytest.w7, PLAINTEXT)
            assert secret_values.read(pytest.w7, value) == PLAINTEXT
            kms_backend.failure = gexc.PermissionDenied(f"echo {PLAINTEXT}")
            with pytest.raises(CustomerKeyError) as err:
                secret_values.read(pytest.w7, value)
            with pytest.raises(CustomerKeyError) as werr:
                secret_values.write(pytest.w7, PLAINTEXT)
            kms_backend.failure = None
        finally:
            logger.remove(handler)
        audit = json.dumps([a.to_mongo().to_dict() for a in AuditLogData.objects(entity="CustomerKmsConfig")], default=str)
        ciphertext = secret_values.parse(value)[2]
        for text in ("".join(sink), audit, str(err.value), str(werr.value)):
            assert PLAINTEXT not in text
        for text in ("".join(sink), audit, str(err.value), str(werr.value)):
            assert ciphertext.decode("latin-1") not in text and value not in text

    # ---- T-024 / T-025 ----
    def test_write_follows_configuration_state(self, kms_backend):
        legacy_old = Utility.encrypt_message("was-legacy")
        rewritten = secret_values.write(pytest.w7, "was-legacy")  # active: rewrite goes to the customer key
        assert secret_values.is_customer_key_value(rewritten) and rewritten != legacy_old
        assert secret_values.read(pytest.w7, rewritten) == "was-legacy"

    def test_in_draining_reads_work_and_writes_go_legacy(self, kms_backend):
        existing = secret_values.write(pytest.w7, "kept")
        LLMSecret._get_collection().insert_one(
            {"llm_type": "openai", "api_key": existing, "models": ["m"], "user": OWNER}
        )
        assert CustomerKmsProcessor.remove_config(pytest.w7, OWNER)["state"] == "draining"
        before = dependents.count_dependents(self._cfg())
        assert secret_values.read(pytest.w7, existing) == "kept"
        kms_backend.calls.clear()
        stored = secret_values.write(pytest.w7, "after-drain")
        assert not secret_values.is_customer_key_value(stored)
        assert Utility.decrypt_message(stored) == "after-drain"
        assert kms_backend.calls == []
        assert dependents.count_dependents(self._cfg()) == before

    # ---- T-026 ----
    def test_status_counts_legacy_values_per_type_and_drops_on_reencryption(self):
        LLMSecret._get_collection().delete_many({"user": OWNER})
        legacy = Utility.encrypt_message("legacy-key")
        llm = LLMSecret._get_collection()
        ids = [
            llm.insert_one({"llm_type": "a", "api_key": legacy, "token": legacy, "models": ["m"], "user": OWNER}).inserted_id,
            llm.insert_one({"llm_type": "b", "api_key": legacy, "models": ["m"], "user": OWNER}).inserted_id,
            llm.insert_one({"llm_type": "c", "api_key": legacy, "models": ["m"], "user": OWNER, "bot": "b1"}).inserted_id,  # bot-scoped
            llm.insert_one({"llm_type": "d", "api_key": legacy, "models": ["m"], "user": STRANGER}).inserted_id,  # other account
        ]
        IdpConfig._get_collection().insert_one(
            {"user": OWNER, "account": [pytest.w7], "organization": "o", "status": True,
             "config": {"client_id": legacy, "client_secret": legacy}}
        )
        status = SecretMigration.status(pytest.w7, OWNER)
        assert status == {"legacy_values": {"llm_secret": 3, "idp_credential": 2}}
        llm.update_one({"_id": ids[1]}, {"$set": {"api_key": secret_values.seal(self._cfg(), "moved")}})
        assert SecretMigration.status(pytest.w7, OWNER)["legacy_values"]["llm_secret"] == 2

    def test_status_contains_no_values_or_ciphertext(self):
        text = json.dumps(SecretMigration.status(pytest.w7, OWNER))
        assert "gAAAA" not in text and secret_values.PREFIX not in text
        assert set(SecretMigration.status(pytest.w7, OWNER)["legacy_values"]) == {"llm_secret", "idp_credential"}

    def test_status_rejects_non_admin(self):
        with pytest.raises(AppException, match="Only an admin"):
            SecretMigration.status(pytest.w7, STRANGER)

    # ---- T-027 ----
    def test_precheck_rejected_unless_draining_and_changes_nothing(self):
        CustomerKmsConfig.objects(account=pytest.w7).update(set__state="active")
        before = self._snapshot()
        with pytest.raises(AppException, match="only available while the key configuration is draining"):
            SecretMigration.precheck(pytest.w7, OWNER)
        assert self._snapshot() == before
        CustomerKmsConfig.objects(account=pytest.w7).delete()
        with pytest.raises(AppException, match="only available while"):
            SecretMigration.precheck(pytest.w7, OWNER)

    def test_precheck_rejects_non_admin(self):
        with pytest.raises(AppException, match="Only an admin"):
            SecretMigration.precheck(pytest.w7, STRANGER)

    def test_precheck_failure_reports_category_and_changes_nothing(self, kms_backend):
        config = CustomerKmsConfig(
            account=pytest.w7, provider="gcp", key_identifier=GCP_KEY, customer_identity=IDENTITY,
            state="draining", user=OWNER,
        ).save()
        LLMSecret._get_collection().insert_one(
            {"llm_type": "z", "api_key": secret_values.seal(config, "pre"), "models": ["m"], "user": OWNER}
        )
        before = self._snapshot()
        kms_backend.failure = gexc.PermissionDenied("x")
        with pytest.raises(CustomerKeyError) as err:
            SecretMigration.precheck(pytest.w7, OWNER)
        assert err.value.category == C.access_denied
        kms_backend.failure = None
        assert self._snapshot() == before

    def test_precheck_passes_when_every_value_decrypts(self):
        values = SecretMigration.precheck(pytest.w7, OWNER)
        assert [v.secret_type for v in values] == ["llm_secret"]
        assert secret_values.unseal(self._cfg(), values[0].value) == "pre"

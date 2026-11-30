import base64
import logging
import os

import pytest
from mongoengine import connect

os.environ["system_file"] = "./tests/testing_data/system.yaml"

from kairon.idp.data_objects import IdpConfig
from kairon.shared.account.data_objects import Account, User
from kairon.shared.admin.data_objects import LLMSecret
from kairon.shared.kms import envelope, secret_values, dependents
from kairon.shared.kms.constants import KmsErrorCategory as C
from kairon.shared.kms.data_objects import CustomerKmsConfig
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.kms.processor import CustomerKmsProcessor
from kairon.shared.utils import Utility

GCP_KEY = "projects/p1/locations/global/keyRings/ring1/cryptoKeys/key1"
GCP_KEY_2 = "projects/p1/locations/global/keyRings/ring1/cryptoKeys/key2"
IDENTITY = "kairon-access@customer-project.iam.gserviceaccount.com"
A_OWNER = "w5_a@example.com"
B_OWNER = "w5_b@example.com"
C_OWNER = "w5_c@example.com"


def _flip(blob: bytes, i: int) -> bytes:
    return blob[:i] + bytes([blob[i] ^ 0x01]) + blob[i + 1:]


class TestWave5:
    @pytest.fixture(autouse=True, scope="class")
    def setup(self):
        Utility.load_environment()
        connect(**Utility.mongoengine_connection(Utility.environment["database"]["url"]))
        emails = [A_OWNER, B_OWNER, C_OWNER]
        Account.objects(user__in=emails).delete()
        User.objects(email__in=emails).delete()
        pytest.w5 = {}
        for name, email in (("a", A_OWNER), ("b", B_OWNER), ("c", C_OWNER)):
            acc = Account(name=f"w5-{name}", user=email).save().id
            User(email=email, first_name="f", last_name="l", password="p", account=acc, user=email).save()
            pytest.w5[name] = acc
        CustomerKmsConfig.objects(account__in=list(pytest.w5.values())).delete()
        pytest.w5_cfg_a = CustomerKmsProcessor.create_config(pytest.w5["a"], A_OWNER, "gcp", GCP_KEY, IDENTITY)
        pytest.w5_cfg_b = CustomerKmsProcessor.create_config(pytest.w5["b"], B_OWNER, "gcp", GCP_KEY_2, IDENTITY)
        yield
        CustomerKmsConfig.objects(account__in=list(pytest.w5.values())).delete()
        LLMSecret.objects(user__in=[A_OWNER, B_OWNER, C_OWNER]).delete()
        IdpConfig.objects(user__in=[A_OWNER, B_OWNER, C_OWNER]).delete()
        User.objects(email__in=emails).delete()
        Account.objects(user__in=emails).delete()

    # ---- T-013 ----
    def test_account_a_ciphertext_fails_under_account_b_configuration(self):
        blob = envelope.encrypt_secret(pytest.w5_cfg_a, "a-secret")
        with pytest.raises(CustomerKeyError) as err:
            envelope.decrypt_secret(pytest.w5_cfg_b, blob)
        assert err.value.category == C.integrity_failure
        assert "a-secret" not in str(err.value)

    def test_value_copied_between_accounts_fails_with_a_category(self):
        value = secret_values.seal(pytest.w5_cfg_a, "a-secret")
        with pytest.raises(CustomerKeyError) as err:
            secret_values.read(pytest.w5["b"], value)
        assert err.value.category == C.configuration_mismatch

    def test_value_copied_to_account_without_configuration_fails(self):
        value = secret_values.seal(pytest.w5_cfg_a, "a-secret")
        with pytest.raises(CustomerKeyError) as err:
            secret_values.read(pytest.w5["c"], value)
        assert err.value.category == C.configuration_mismatch

    def test_every_modified_byte_fails_with_integrity_failure_and_no_plaintext(self):
        blob = envelope.encrypt_secret(pytest.w5_cfg_a, "tamper-me")
        for i in range(len(blob)):
            try:
                out = envelope.decrypt_secret(pytest.w5_cfg_a, _flip(blob, i))
            except CustomerKeyError as err:
                assert err.category == C.integrity_failure, (i, err.category)
            else:  # pragma: no cover
                pytest.fail(f"byte {i} accepted, returned {out!r}")

    def test_truncated_or_empty_ciphertext_fails_with_integrity_failure(self):
        blob = envelope.encrypt_secret(pytest.w5_cfg_a, "x")
        for bad in (b"", blob[:3], blob[:10], blob[:-1]):
            with pytest.raises(CustomerKeyError) as err:
                envelope.decrypt_secret(pytest.w5_cfg_a, bad)
            assert err.value.category == C.integrity_failure

    def test_tampered_stored_value_fails_through_reader(self):
        value = secret_values.seal(pytest.w5_cfg_a, "tamper-me")
        head, config_id, fp, b64 = value.split("$")
        raw = base64.urlsafe_b64decode(b64)
        bad = "$".join([head, config_id, fp, base64.urlsafe_b64encode(_flip(raw, len(raw) - 1)).decode()])
        with pytest.raises(CustomerKeyError) as err:
            secret_values.read(pytest.w5["a"], bad)
        assert err.value.category == C.integrity_failure

    # ---- T-014 ----
    def test_each_use_makes_its_own_decrypt_call(self, kms_backend):
        value = secret_values.seal(pytest.w5_cfg_a, "per-use")
        kms_backend.calls.clear()
        assert secret_values.read(pytest.w5["a"], value) == "per-use"
        assert secret_values.read(pytest.w5["a"], value) == "per-use"
        assert kms_backend.calls == ["decrypt", "decrypt"]

    def test_decrypted_value_is_not_reused_across_requests(self, kms_backend):
        from google.api_core import exceptions as gexc

        value = secret_values.seal(pytest.w5_cfg_a, "no-cache")
        assert secret_values.read(pytest.w5["a"], value) == "no-cache"
        kms_backend.failure = gexc.PermissionDenied("revoked")
        with pytest.raises(CustomerKeyError) as err:
            secret_values.read(pytest.w5["a"], value)
        assert err.value.category == C.access_denied

    def test_plaintext_is_not_in_logs_database_or_module_state(self, caplog):
        secret = "plaintext-hygiene-9f3a"
        with caplog.at_level(logging.DEBUG):
            value = secret_values.seal(pytest.w5_cfg_a, secret)
            assert secret_values.read(pytest.w5["a"], value) == secret
        assert secret not in caplog.text
        assert secret not in value
        for module in (envelope, secret_values):
            assert not any(
                isinstance(v, (str, bytes)) and secret.encode() in (v if isinstance(v, bytes) else v.encode())
                for v in vars(module).values()
            )
        assert CustomerKmsConfig.objects(account=pytest.w5["a"]).first().to_mongo().to_dict().get("value") is None

    # ---- T-015 ----
    def test_dependent_count_counts_customer_key_values_per_configuration(self):
        coll_llm = LLMSecret._get_collection()
        coll_idp = IdpConfig._get_collection()
        mine = f"{secret_values.PREFIX}${pytest.w5_cfg_a.id}${secret_values.key_fingerprint(pytest.w5_cfg_a)}$QUJD"
        theirs = f"{secret_values.PREFIX}${pytest.w5_cfg_b.id}${secret_values.key_fingerprint(pytest.w5_cfg_b)}$QUJD"
        coll_llm.insert_many([
            {"llm_type": "openai", "api_key": mine, "token": mine, "models": ["m"], "user": A_OWNER},
            {"llm_type": "openai", "api_key": mine, "models": ["m"], "user": A_OWNER, "bot": ""},
            {"llm_type": "openai", "api_key": mine, "models": ["m"], "user": A_OWNER, "bot": "bot-1"},  # bot-scoped
            {"llm_type": "openai", "api_key": theirs, "models": ["m"], "user": B_OWNER},
            {"llm_type": "openai", "api_key": "gAAAAAlegacy", "models": ["m"], "user": A_OWNER},
        ])
        coll_idp.insert_many([
            {"user": A_OWNER, "account": [pytest.w5["a"]], "organization": "o", "status": True,
             "config": {"client_id": mine, "client_secret": mine}},
            {"user": B_OWNER, "account": [pytest.w5["b"]], "organization": "o2", "status": True,
             "config": {"client_id": theirs, "client_secret": "gAAAAAlegacy"}},
        ])
        assert dependents.count_by_type(pytest.w5_cfg_a) == {"llm_secret": 3, "idp_credential": 2}
        assert dependents.count_dependents(pytest.w5_cfg_a) == 5
        assert dependents.count_dependents(pytest.w5_cfg_b) == 2

    def test_dependent_count_is_zero_when_nothing_is_stored_under_it(self):
        cfg_c = CustomerKmsProcessor.create_config(pytest.w5["c"], C_OWNER, "gcp", GCP_KEY, IDENTITY)
        assert dependents.count_dependents(cfg_c) == 0

    # ---- T-016 ----
    def test_account_without_configuration_stores_legacy_and_makes_no_kms_call(self, kms_backend):
        CustomerKmsConfig.objects(account=pytest.w5["c"]).delete()
        kms_backend.calls.clear()
        stored = secret_values.write(pytest.w5["c"], "legacy-store")
        assert not secret_values.is_customer_key_value(stored)
        assert Utility.decrypt_message(stored) == "legacy-store"
        assert secret_values.read(pytest.w5["c"], stored) == "legacy-store"
        assert kms_backend.calls == []

    def test_configured_active_account_stores_customer_key(self, kms_backend):
        kms_backend.calls.clear()
        stored = secret_values.write(pytest.w5["a"], "cust-store")
        assert secret_values.is_customer_key_value(stored)
        assert kms_backend.calls == ["encrypt"]
        assert secret_values.read(pytest.w5["a"], stored) == "cust-store"

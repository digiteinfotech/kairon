import os

import pytest
from mongoengine import connect

os.environ["system_file"] = "./tests/testing_data/system.yaml"

from kairon.shared.account.data_objects import Account
from kairon.shared.kms import secret_values
from kairon.shared.kms.constants import KmsErrorCategory as C
from kairon.shared.kms.data_objects import CustomerKmsConfig
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.kms.processor import CustomerKmsProcessor
from kairon.shared.utils import Utility

GCP_KEY = "projects/p1/locations/global/keyRings/ring1/cryptoKeys/key1"
GCP_KEY_2 = "projects/p1/locations/global/keyRings/ring1/cryptoKeys/key2"
IDENTITY = "kairon-access@customer-project.iam.gserviceaccount.com"
OWNER = "values_owner@example.com"


class TestSecretValues:
    @pytest.fixture(autouse=True, scope="class")
    def setup(self):
        Utility.load_environment()
        connect(**Utility.mongoengine_connection(Utility.environment["database"]["url"]))
        Account.objects(user=OWNER).delete()
        pytest.sv_account = Account(name="sv", user=OWNER).save().id
        CustomerKmsConfig.objects(account=pytest.sv_account).delete()
        pytest.sv_config = CustomerKmsProcessor.create_config(pytest.sv_account, OWNER, "gcp", GCP_KEY, IDENTITY)
        yield
        CustomerKmsConfig.objects(account=pytest.sv_account).delete()
        Account.objects(user=OWNER).delete()

    # T-012
    def test_value_records_scheme_and_configuration(self):
        value = secret_values.seal(pytest.sv_config, "api-key-1")
        assert secret_values.is_customer_key_value(value)
        config_id, fingerprint, ciphertext = secret_values.parse(value)
        assert config_id == str(pytest.sv_config.id)
        assert fingerprint == secret_values.key_fingerprint(pytest.sv_config)
        assert "api-key-1" not in value and ciphertext

    def test_reader_picks_scheme_from_value_alone(self, kms_backend):
        legacy = Utility.encrypt_message("legacy-secret")
        assert not secret_values.is_customer_key_value(legacy)
        kms_backend.calls.clear()
        assert secret_values.read(pytest.sv_account, legacy) == "legacy-secret"
        assert kms_backend.calls == []
        customer = secret_values.seal(pytest.sv_config, "customer-secret")
        kms_backend.calls.clear()
        assert secret_values.read(pytest.sv_account, customer) == "customer-secret"
        assert kms_backend.calls == ["decrypt"]

    def test_legacy_value_reads_even_when_account_has_no_configuration(self, kms_backend):
        legacy = Utility.encrypt_message("old")
        kms_backend.calls.clear()
        assert secret_values.read(987654, legacy) == "old"
        assert kms_backend.calls == []

    @pytest.mark.parametrize(
        "bad", ["ckms1$only-two", "ckms1$a$b$c$d", "ckms1$a$b$@@@not-base64@@@", "ckms1$"]
    )
    def test_malformed_customer_key_value_is_integrity_failure(self, bad):
        with pytest.raises(CustomerKeyError) as err:
            secret_values.read(pytest.sv_account, bad)
        assert err.value.category == C.integrity_failure

    def test_is_customer_key_value_handles_non_strings(self):
        assert not secret_values.is_customer_key_value(None)
        assert not secret_values.is_customer_key_value(b"ckms1$x")

import os

import pytest
from mongoengine import connect, NotUniqueError, ValidationError

os.environ["system_file"] = "./tests/testing_data/system.yaml"

from kairon.exceptions import AppException
from kairon.shared.kms.constants import KmsErrorCategory
from kairon.shared.kms.data_objects import CustomerKmsConfig
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.utils import Utility


class TestKmsFoundation:

    @pytest.fixture(autouse=True, scope="class")
    def setup(self):
        Utility.load_environment()
        connect(**Utility.mongoengine_connection(Utility.environment["database"]["url"]))
        CustomerKmsConfig.objects().delete()
        yield
        CustomerKmsConfig.objects().delete()

    def test_error_categories_are_the_agreed_list(self):
        assert [c.value for c in KmsErrorCategory] == [
            "access denied",
            "key not found",
            "key disabled or deleted",
            "provider unreachable",
            "configuration mismatch",
            "integrity failure",
        ]

    @pytest.mark.parametrize("category", list(KmsErrorCategory))
    def test_error_states_exactly_one_category(self, category):
        err = CustomerKeyError(category)
        assert isinstance(err, AppException)
        assert err.category == category
        message = str(err)
        assert category.value in message
        assert not any(c.value in message for c in KmsErrorCategory if c != category)

    def test_error_rejects_unknown_category(self):
        with pytest.raises(ValueError):
            CustomerKeyError("something else")

    def test_error_carries_no_secret_or_ciphertext(self):
        err = CustomerKeyError("integrity failure")
        assert err.args == ("Customer key error: integrity failure",)

    def test_config_has_no_credential_field(self):
        forbidden = ("access_key", "secret_key", "private_key", "credential", "password", "token", "json")
        for field in CustomerKmsConfig._fields:
            assert not any(word in field.lower() for word in forbidden), field

    def test_one_configuration_per_account(self):
        CustomerKmsConfig(
            account=11, provider="gcp", key_identifier="k1", customer_identity="sa@x", user="a@b.c"
        ).save()
        with pytest.raises(NotUniqueError):
            CustomerKmsConfig(
                account=11, provider="aws", key_identifier="k2", customer_identity="role", user="a@b.c"
            ).save()
        assert CustomerKmsConfig.objects(account=11).count() == 1
        CustomerKmsConfig(
            account=12, provider="aws", key_identifier="k3", customer_identity="role", user="a@b.c"
        ).save()
        assert CustomerKmsConfig.objects(account__in=[11, 12]).count() == 2

    def test_state_defaults_active_and_rejects_unknown(self):
        cfg = CustomerKmsConfig.objects(account=11).get()
        assert cfg.state == "active"
        cfg.state = "removed"
        with pytest.raises(ValidationError):
            cfg.validate()

    def test_provider_rejects_unknown(self):
        cfg = CustomerKmsConfig(
            account=13, provider="azure", key_identifier="k", customer_identity="i", user="a@b.c"
        )
        with pytest.raises(ValidationError):
            cfg.validate()

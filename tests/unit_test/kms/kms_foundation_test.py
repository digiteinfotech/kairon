import os

import pytest
from mongoengine import connect, NotUniqueError, ValidationError

os.environ["system_file"] = "./tests/testing_data/system.yaml"

from kairon.exceptions import AppException
from kairon.shared.kms.constants import KmsErrorCategory
from kairon.shared.kms.data_objects import KmsManager, KmsSecretItem
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.utils import Utility


class TestErrorCategories:
    # T-001
    def test_error_categories_are_the_agreed_list(self):
        assert [c.value for c in KmsErrorCategory] == [
            "access denied", "key not found", "key disabled or deleted",
            "provider unreachable", "configuration mismatch", "integrity failure",
        ]

    @pytest.mark.parametrize("category", list(KmsErrorCategory))
    def test_error_states_exactly_one_category(self, category):
        err = CustomerKeyError(category)
        assert isinstance(err, AppException) and err.category == category
        assert category.value in str(err)
        assert not any(c.value in str(err) for c in KmsErrorCategory if c != category)

    def test_unknown_category_is_rejected(self):
        with pytest.raises(ValueError):
            CustomerKeyError("something else")

    def test_error_carries_no_secret_or_ciphertext(self):
        assert CustomerKeyError("integrity failure").args == ("Customer key error: integrity failure",)

    def test_validation_errors_are_plain_and_carry_no_category(self):
        err = AppException("Key identifier does not match the gcp key format")
        assert not isinstance(err, CustomerKeyError)
        assert not any(c.value in str(err) for c in KmsErrorCategory)


class TestEntryModel:
    @pytest.fixture(autouse=True, scope="class")
    def setup(self):
        Utility.load_environment()
        connect(**Utility.mongoengine_connection(Utility.environment["database"]["url"]))
        KmsManager.objects(bot__startswith="found-").delete()
        yield
        KmsManager.objects(bot__startswith="found-").delete()

    def _entry(self, bot, account=1, **kw):
        return KmsManager(bot=bot, account=account, provider="gcp", key_identifier="k", customer_identity="i",
                          user="u@x.com", **kw)

    # T-002
    def test_entry_holds_the_agreed_fields_only(self):
        assert set(KmsManager._fields) == {
            "id", "bot", "account", "provider", "key_identifier", "customer_identity", "secrets",
            "user", "status", "timestamp", "updated_on",
        }

    def test_item_holds_scheme_and_fingerprint_per_item(self):
        assert set(KmsSecretItem._fields) == {
            "llm_type", "field", "ciphertext", "scheme", "key_fingerprint", "updated_on",
        }

    def test_entry_has_no_scheme_and_no_credential_field(self):
        assert "scheme" not in KmsManager._fields
        forbidden = ("access_key", "secret_key", "private_key", "credential", "password", "token", "json")
        for name in list(KmsManager._fields) + list(KmsSecretItem._fields):
            assert not any(w in name for w in forbidden), name

    def test_status_defaults_active_and_rejects_unknown(self):
        entry = self._entry("found-1")
        assert entry.status == "active"
        entry.status = "gone"
        with pytest.raises(ValidationError):
            entry.validate()

    def test_one_entry_per_bot_but_account_is_not_unique(self):
        self._entry("found-2", account=7).save()
        self._entry("found-3", account=7).save()
        with pytest.raises(NotUniqueError):
            self._entry("found-2", account=8).save()
        assert KmsManager.objects(account=7, bot__startswith="found-").count() == 2

    def test_field_and_provider_choices(self):
        item = KmsSecretItem(llm_type="openai", field="password", ciphertext="c", scheme="s", key_fingerprint="f")
        with pytest.raises(ValidationError):
            item.validate()
        entry = self._entry("found-4")
        entry.provider = "azure"
        with pytest.raises(ValidationError):
            entry.validate()

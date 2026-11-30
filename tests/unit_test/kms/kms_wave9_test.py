import os

import pytest
from google.api_core import exceptions as gexc
from mongoengine import connect

os.environ["system_file"] = "./tests/testing_data/system.yaml"

from kairon.idp.data_objects import IdpConfig
from kairon.idp.processor import IDPProcessor
from kairon.shared.account.data_objects import Account, User
from kairon.shared.kms import secret_values, dependents
from kairon.shared.kms.constants import KmsErrorCategory as C
from kairon.shared.kms.data_objects import CustomerKmsConfig
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.kms.migration import SecretMigration
from kairon.shared.kms.processor import CustomerKmsProcessor
from kairon.shared.utils import Utility

GCP_KEY = "projects/p1/locations/global/keyRings/ring1/cryptoKeys/key1"
IDENTITY = "kairon-access@customer-project.iam.gserviceaccount.com"
OWNER = "w9_owner@example.com"
SECOND = "w9_second@example.com"
CID, CSECRET = "client-id-abcdef", "client-secret-uvwxyz"


def _idp(account_list, realm, user=OWNER):
    return IdpConfig(
        user=user, account=account_list, organization=f"org-{realm}", realm_name=realm,
        config={"client_id": CID, "client_secret": CSECRET, "realm_name": realm},
    ).save()


class TestWave9:
    @pytest.fixture(autouse=True, scope="class")
    def setup(self):
        Utility.load_environment()
        original_idp_url = Utility.environment["idp"].get("server_url")
        Utility.environment["idp"]["server_url"] = "http://idp.test"
        connect(**Utility.mongoengine_connection(Utility.environment["database"]["url"]))
        emails = [OWNER, SECOND]
        Account.objects(user__in=emails).delete()
        User.objects(email__in=emails).delete()
        pytest.w9 = Account(name="w9", user=OWNER).save().id
        pytest.w9_second = Account(name="w9-2", user=SECOND).save().id
        User(email=OWNER, first_name="f", last_name="l", password="p", account=pytest.w9, user=OWNER).save()
        CustomerKmsConfig.objects(account__in=[pytest.w9, pytest.w9_second]).delete()
        IdpConfig.objects(user__in=emails).delete()
        yield
        Utility.environment["idp"]["server_url"] = original_idp_url
        CustomerKmsConfig.objects(account__in=[pytest.w9, pytest.w9_second]).delete()
        IdpConfig.objects(user__in=emails).delete()
        User.objects(email__in=emails).delete()
        Account.objects(user__in=emails).delete()

    def _raw(self, realm):
        return IdpConfig._get_collection().find_one({"realm_name": realm})["config"]

    def _masked(self, account):
        out = IDPProcessor.get_idp_config(account)
        return out["client_id"], out["client_secret"]

    # ---- T-034 ----
    def test_legacy_idp_credentials_still_read_after_a_configuration_is_enabled(self):
        _idp([pytest.w9], "legacy-realm")
        raw = self._raw("legacy-realm")
        assert not secret_values.is_customer_key_value(raw["client_id"])
        legacy_masked = self._masked(pytest.w9)
        CustomerKmsProcessor.create_config(pytest.w9, OWNER, "gcp", GCP_KEY, IDENTITY)
        assert self._masked(pytest.w9) == legacy_masked
        assert self._raw("legacy-realm") == raw  # enabling rewrites nothing
        IdpConfig.objects(realm_name="legacy-realm").delete()

    def test_new_idp_credentials_use_the_customer_key_and_read_back_the_original(self):
        _idp([pytest.w9], "new-realm")
        raw = self._raw("new-realm")
        assert secret_values.is_customer_key_value(raw["client_id"])
        assert secret_values.is_customer_key_value(raw["client_secret"])
        assert CID not in raw["client_id"] and CSECRET not in raw["client_secret"]
        assert secret_values.read(pytest.w9, raw["client_id"]) == CID
        assert secret_values.read(pytest.w9, raw["client_secret"]) == CSECRET
        # masked API output has the same shape as for a legacy account
        assert self._masked(pytest.w9) == (CID[:-5] + "*****", CSECRET[:-5] + "*****")

    def test_resaving_without_touching_the_credentials_changes_nothing(self):
        before = self._raw("new-realm")
        loaded = IdpConfig.objects(realm_name="new-realm").get()
        loaded.organization = "renamed"
        loaded.save()
        assert self._raw("new-realm") == before

    def test_configuration_of_the_account_on_the_idp_config_is_used(self):
        # the first listed account owns the config; the second account has none of its own
        _idp([pytest.w9, pytest.w9_second], "shared-realm")
        raw = self._raw("shared-realm")
        assert raw["client_id"].split("$")[1] == str(CustomerKmsProcessor.get_config(pytest.w9).id)
        assert self._masked(pytest.w9_second) == (CID[:-5] + "*****", CSECRET[:-5] + "*****")
        IdpConfig.objects(realm_name="shared-realm").delete()

    def test_idp_save_and_read_fail_closed_when_kms_is_unusable(self, kms_backend):
        before = IdpConfig._get_collection().count_documents({})
        kms_backend.failure = gexc.ServiceUnavailable("x")
        with pytest.raises(CustomerKeyError) as save_err:
            _idp([pytest.w9], "failing-realm")
        assert save_err.value.category == C.provider_unreachable
        assert IdpConfig._get_collection().count_documents({}) == before
        with pytest.raises(CustomerKeyError) as read_err:
            IDPProcessor.get_idp_config(pytest.w9)
        assert read_err.value.category == C.provider_unreachable

    # ---- T-032 ----
    def test_successful_move_back_leaves_zero_dependents_and_removal_completes(self):
        config = CustomerKmsProcessor.get_config(pytest.w9)
        assert dependents.count_dependents(config) == 2  # the realm saved above: client id and secret
        assert CustomerKmsProcessor.remove_config(pytest.w9, OWNER) == {"state": "draining", "dependent_secrets": 2}
        result = SecretMigration.move_back(pytest.w9, OWNER)
        assert result == {"moved": 2, "remaining": 0, "removed": True}
        assert CustomerKmsProcessor.get_config(pytest.w9) is None  # account now has no configuration
        assert dependents.count_dependents(config) == 0
        raw = self._raw("new-realm")
        assert Utility.decrypt_message(raw["client_id"]) == CID
        assert Utility.decrypt_message(raw["client_secret"]) == CSECRET
        assert self._masked(pytest.w9) == (CID[:-5] + "*****", CSECRET[:-5] + "*****")

import inspect
import os

import pytest
from mongoengine import connect

os.environ["system_file"] = "./tests/testing_data/system.yaml"

from kairon.exceptions import AppException
from kairon.shared.account.data_objects import Account, Bot
from kairon.shared.kms.data_objects import CustomerKmsConfig
from kairon.shared.kms.processor import CustomerKmsProcessor
from kairon.shared.utils import Utility

GCP_KEY = "projects/p1/locations/global/keyRings/ring1/cryptoKeys/key1"
GCP_KEY_2 = "projects/p1/locations/global/keyRings/ring1/cryptoKeys/key2"
AWS_KEY = "arn:aws:kms:us-east-1:123456789012:key/1234abcd-12ab-34cd-56ef-1234567890ab"
AWS_ALIAS = "arn:aws:kms:us-east-1:123456789012:alias/my-key"
AWS_MRK = "arn:aws:kms:us-east-1:123456789012:key/mrk-1234abcd12ab34cd56ef1234567890ab"
IDENTITY = "kairon-access@customer-project.iam.gserviceaccount.com"


class TestCustomerKmsConfig:
    @pytest.fixture(autouse=True, scope="class")
    def setup(self):
        Utility.load_environment()
        connect(**Utility.mongoengine_connection(Utility.environment["database"]["url"]))
        pytest.kms_owner = "kms_owner@example.com"
        pytest.kms_other = "kms_other@example.com"
        Account.objects(user__in=[pytest.kms_owner, pytest.kms_other]).delete()
        pytest.kms_account = Account(name="kms-acc", user=pytest.kms_owner).save().id
        pytest.kms_other_account = Account(name="kms-acc-2", user=pytest.kms_other).save().id
        pytest.kms_bot = str(Bot(name="kms-bot", account=pytest.kms_account, user=pytest.kms_owner).save().id)
        CustomerKmsConfig.objects(account__in=[pytest.kms_account, pytest.kms_other_account]).delete()
        yield
        CustomerKmsConfig.objects(account__in=[pytest.kms_account, pytest.kms_other_account]).delete()
        Bot.objects(account=pytest.kms_account).delete()
        Account.objects(user__in=[pytest.kms_owner, pytest.kms_other]).delete()

    # T-004
    @pytest.mark.parametrize(
        "provider,key",
        [("gcp", GCP_KEY), ("aws", AWS_KEY), ("aws", AWS_ALIAS), ("aws", AWS_MRK)],
    )
    def test_valid_provider_and_key(self, provider, key):
        CustomerKmsProcessor.validate_provider_and_key(provider, key)

    @pytest.mark.parametrize("provider", ["azure", "", "GCP", None])
    def test_other_provider_rejected_nothing_stored(self, provider):
        with pytest.raises(AppException, match="Unsupported provider"):
            CustomerKmsProcessor.create_config(
                pytest.kms_account, pytest.kms_owner, provider, GCP_KEY, IDENTITY
            )
        assert CustomerKmsConfig.objects(account=pytest.kms_account).count() == 0

    @pytest.mark.parametrize(
        "provider,key",
        [("gcp", AWS_KEY), ("aws", GCP_KEY), ("gcp", "projects/p1"), ("aws", "arn:aws:kms:bad"), ("gcp", "")],
    )
    def test_mismatched_key_format_rejected_nothing_stored(self, provider, key):
        with pytest.raises(AppException, match="does not match"):
            CustomerKmsProcessor.create_config(
                pytest.kms_account, pytest.kms_owner, provider, key, IDENTITY
            )
        assert CustomerKmsConfig.objects(account=pytest.kms_account).count() == 0

    # T-005
    def test_non_admin_cannot_create(self):
        with pytest.raises(AppException, match="Only an admin"):
            CustomerKmsProcessor.create_config(
                pytest.kms_account, pytest.kms_other, "gcp", GCP_KEY, IDENTITY
            )
        assert CustomerKmsConfig.objects(account=pytest.kms_account).count() == 0

    def test_admin_creates(self):
        config = CustomerKmsProcessor.create_config(
            pytest.kms_account, pytest.kms_owner, "gcp", GCP_KEY, IDENTITY
        )
        assert (config.provider, config.key_identifier, config.state) == ("gcp", GCP_KEY, "active")
        assert config.customer_identity == IDENTITY

    def test_second_create_leaves_one_configuration(self):
        with pytest.raises(AppException, match="already exists"):
            CustomerKmsProcessor.create_config(
                pytest.kms_account, pytest.kms_owner, "aws", AWS_KEY, "arn:aws:iam::1:role/r"
            )
        assert CustomerKmsConfig.objects(account=pytest.kms_account).count() == 1

    def test_non_admin_cannot_change_or_remove_and_config_unchanged(self):
        with pytest.raises(AppException, match="Only an admin"):
            CustomerKmsProcessor.change_config(
                pytest.kms_account, pytest.kms_other, key_identifier=GCP_KEY_2
            )
        with pytest.raises(AppException, match="Only an admin"):
            CustomerKmsProcessor.remove_config(pytest.kms_account, pytest.kms_other)
        config = CustomerKmsProcessor.get_config(pytest.kms_account)
        assert config.key_identifier == GCP_KEY

    def test_admin_of_another_account_cannot_touch_this_account(self):
        with pytest.raises(AppException, match="Only an admin"):
            CustomerKmsProcessor.remove_config(pytest.kms_account, pytest.kms_other)

    def test_admin_changes(self):
        config = CustomerKmsProcessor.change_config(
            pytest.kms_account, pytest.kms_owner, key_identifier=GCP_KEY_2
        )
        assert config.key_identifier == GCP_KEY_2
        assert CustomerKmsProcessor.get_config(pytest.kms_account).key_identifier == GCP_KEY_2

    def test_change_validates_key_format(self):
        with pytest.raises(AppException, match="does not match"):
            CustomerKmsProcessor.change_config(
                pytest.kms_account, pytest.kms_owner, provider="aws"
            )
        assert CustomerKmsProcessor.get_config(pytest.kms_account).provider == "gcp"

    # T-006
    def test_bot_resolves_to_account_configuration(self):
        config = CustomerKmsProcessor.get_config_for_bot(pytest.kms_bot)
        assert config.account == pytest.kms_account
        assert config.key_identifier == GCP_KEY_2

    def test_bot_of_account_without_configuration_resolves_to_none(self):
        other_bot = str(Bot(name="kms-bot-2", account=pytest.kms_other_account, user=pytest.kms_other).save().id)
        try:
            assert CustomerKmsProcessor.get_config_for_bot(other_bot) is None
        finally:
            Bot.objects(id=other_bot).delete()

    def test_unknown_bot_rejected(self):
        with pytest.raises(AppException, match="Bot does not exist"):
            CustomerKmsProcessor.get_config_for_bot("64b7f0f0f0f0f0f0f0f0f0f0")

    def test_no_way_to_set_a_per_bot_configuration(self):
        assert "bot" not in CustomerKmsConfig._fields
        for fn in (
            CustomerKmsProcessor.create_config,
            CustomerKmsProcessor.change_config,
            CustomerKmsProcessor.remove_config,
        ):
            assert "bot" not in inspect.signature(fn).parameters

    def test_admin_removes(self):
        CustomerKmsProcessor.remove_config(pytest.kms_account, pytest.kms_owner)
        assert CustomerKmsProcessor.get_config(pytest.kms_account) is None
        with pytest.raises(AppException, match="No key configuration"):
            CustomerKmsProcessor.remove_config(pytest.kms_account, pytest.kms_owner)

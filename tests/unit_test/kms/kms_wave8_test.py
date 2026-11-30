import os
from unittest import mock

import pytest
from google.api_core import exceptions as gexc
from mongoengine import connect, signals, Document, StringField, LongField

os.environ["system_file"] = "./tests/testing_data/system.yaml"

from kairon.exceptions import AppException
from kairon.shared.account.data_objects import Account, User
from kairon.shared.admin.data_objects import LLMSecret
from kairon.shared.kms import secret_values
from kairon.shared.kms.constants import KmsErrorCategory as C
from kairon.shared.kms.data_objects import CustomerKmsConfig
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.kms.migration import SecretMigration
from kairon.shared.kms.processor import CustomerKmsProcessor
from kairon.shared.utils import Utility

GCP_KEY = "projects/p1/locations/global/keyRings/ring1/cryptoKeys/key1"
IDENTITY = "kairon-access@customer-project.iam.gserviceaccount.com"
OWNER = "w8_owner@example.com"
STRANGER = "w8_stranger@example.com"


class W8Holder(Document):
    """Scratch store that uses the save hook the covered stores will use."""

    account = LongField(required=True)
    note = StringField()
    secret = StringField()
    meta = {"collection": "w8_holder"}

    @classmethod
    def pre_save_post_validation(cls, sender, document, **kwargs):
        secret_values.encrypt_on_save(document, "secret", document.account)


signals.pre_save_post_validation.connect(W8Holder.pre_save_post_validation, sender=W8Holder)


class TestWave8:
    @pytest.fixture(autouse=True, scope="class")
    def setup(self):
        Utility.load_environment()
        connect(**Utility.mongoengine_connection(Utility.environment["database"]["url"]))
        emails = [OWNER, STRANGER]
        Account.objects(user__in=emails).delete()
        User.objects(email__in=emails).delete()
        pytest.w8 = Account(name="w8", user=OWNER).save().id
        pytest.w8_other = Account(name="w8-o", user=STRANGER).save().id
        User(email=OWNER, first_name="f", last_name="l", password="p", account=pytest.w8, user=OWNER).save()
        CustomerKmsConfig.objects(account__in=[pytest.w8, pytest.w8_other]).delete()
        W8Holder.objects().delete()
        LLMSecret.objects(user=OWNER).delete()
        yield
        CustomerKmsConfig.objects(account__in=[pytest.w8, pytest.w8_other]).delete()
        W8Holder.objects().delete()
        LLMSecret.objects(user=OWNER).delete()
        User.objects(email__in=emails).delete()
        Account.objects(user__in=emails).delete()

    def _raw(self, doc_id):
        return W8Holder._get_collection().find_one({"_id": doc_id})["secret"]

    def _cfg(self):
        return CustomerKmsProcessor.get_config(pytest.w8)

    # ---- T-028 ----
    def test_update_without_touching_the_secret_leaves_legacy_value_unchanged(self):
        holder = W8Holder(account=pytest.w8, note="n1", secret="legacy-plain").save()
        legacy_value = self._raw(holder.id)
        assert not secret_values.is_customer_key_value(legacy_value)
        CustomerKmsProcessor.create_config(pytest.w8, OWNER, "gcp", GCP_KEY, IDENTITY)
        loaded = W8Holder.objects(id=holder.id).get()
        loaded.note = "n2"
        loaded.save()
        assert self._raw(holder.id) == legacy_value
        loaded.save()
        assert self._raw(holder.id) == legacy_value
        pytest.w8_holder = holder.id
        pytest.w8_legacy_value = legacy_value

    def test_rewriting_the_secret_moves_it_to_the_customer_key(self):
        loaded = W8Holder.objects(id=pytest.w8_holder).get()
        loaded.secret = "legacy-plain"
        loaded.save()
        raw = self._raw(pytest.w8_holder)
        assert secret_values.is_customer_key_value(raw) and raw != pytest.w8_legacy_value
        assert secret_values.read(pytest.w8, raw) == "legacy-plain"

    # ---- T-029 ----
    def test_new_secret_in_active_account_uses_the_customer_key(self, kms_backend):
        holder = W8Holder(account=pytest.w8, secret="brand-new").save()
        assert secret_values.is_customer_key_value(self._raw(holder.id))
        assert secret_values.read(pytest.w8, self._raw(holder.id)) == "brand-new"

    def test_kms_unavailable_at_save_fails_and_writes_nothing(self, kms_backend):
        before = W8Holder._get_collection().count_documents({})
        kms_backend.failure = gexc.ServiceUnavailable("x")
        with mock.patch.object(Utility, "encrypt_message", side_effect=AssertionError("legacy fallback")):
            with pytest.raises(CustomerKeyError) as err:
                W8Holder(account=pytest.w8, secret="must-not-land").save()
        assert err.value.category == C.provider_unreachable
        assert W8Holder._get_collection().count_documents({}) == before
        assert W8Holder._get_collection().count_documents({"secret": {"$regex": "must-not-land"}}) == 0

    # ---- T-030 ----
    def test_cancel_rejected_for_non_admin_and_when_not_draining(self):
        with pytest.raises(AppException, match="Only an admin"):
            CustomerKmsProcessor.cancel_removal(pytest.w8, STRANGER)
        with pytest.raises(AppException, match="not draining"):
            CustomerKmsProcessor.cancel_removal(pytest.w8, OWNER)

    def test_cancel_returns_to_active_and_next_write_uses_the_customer_key(self):
        LLMSecret._get_collection().insert_one(
            {"llm_type": "dep", "api_key": secret_values.seal(self._cfg(), "dep"), "models": ["m"], "user": OWNER}
        )
        assert CustomerKmsProcessor.remove_config(pytest.w8, OWNER)["state"] == "draining"
        assert not secret_values.is_customer_key_value(secret_values.write(pytest.w8, "while-draining"))
        assert CustomerKmsProcessor.cancel_removal(pytest.w8, OWNER).state == "active"
        assert secret_values.is_customer_key_value(secret_values.write(pytest.w8, "after-cancel"))

    def test_cancel_after_removal_completed_is_rejected(self):
        W8Holder.objects().delete()
        LLMSecret.objects(user=OWNER).delete()
        CustomerKmsProcessor.remove_config(pytest.w8, OWNER)
        assert self._cfg() is None
        with pytest.raises(AppException, match="No key configuration"):
            CustomerKmsProcessor.cancel_removal(pytest.w8, OWNER)
        assert self._cfg() is None

    # ---- T-031 ----
    def _draining_with_values(self, n=3):
        CustomerKmsConfig.objects(account=pytest.w8).delete()
        config = CustomerKmsProcessor.create_config(pytest.w8, OWNER, "gcp", GCP_KEY, IDENTITY)
        coll = LLMSecret._get_collection()
        coll.delete_many({"user": OWNER})
        originals = {}
        for i in range(n):
            plain = f"moveback-{i}"
            ident = coll.insert_one(
                {"llm_type": f"t{i}", "api_key": secret_values.seal(config, plain), "models": ["m"], "user": OWNER}
            ).inserted_id
            originals[ident] = plain
        assert CustomerKmsProcessor.remove_config(pytest.w8, OWNER) == {"state": "draining", "dependent_secrets": n}
        return originals

    def test_move_back_values_read_back_equal_and_removal_completes(self):
        originals = self._draining_with_values()
        result = SecretMigration.move_back(pytest.w8, OWNER)
        assert result == {"moved": 3, "remaining": 0, "removed": True}
        for ident, plain in originals.items():
            stored = LLMSecret._get_collection().find_one({"_id": ident})["api_key"]
            assert not secret_values.is_customer_key_value(stored)
            assert Utility.decrypt_message(stored) == plain
        assert self._cfg() is None

    def test_failure_partway_leaves_one_scheme_per_value_and_rerun_finishes(self):
        originals = self._draining_with_values()
        real = Utility.encrypt_message
        calls = {"n": 0}

        def flaky(msg):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("disk full")
            return real(msg)

        with mock.patch.object(Utility, "encrypt_message", side_effect=flaky):
            with pytest.raises(RuntimeError):
                SecretMigration.move_back(pytest.w8, OWNER)
        schemes = []
        for ident, plain in originals.items():
            stored = LLMSecret._get_collection().find_one({"_id": ident})["api_key"]
            if secret_values.is_customer_key_value(stored):
                assert secret_values.read(pytest.w8, stored) == plain
                schemes.append("customer")
            else:
                assert Utility.decrypt_message(stored) == plain
                schemes.append("legacy")
        assert sorted(schemes) == ["customer", "customer", "legacy"]
        assert self._cfg() is not None and self._cfg().state == "draining"
        result = SecretMigration.move_back(pytest.w8, OWNER)
        assert result["removed"] is True and result["remaining"] == 0 and result["moved"] == 2
        assert self._cfg() is None

    def test_value_changed_since_the_check_is_not_overwritten(self):
        originals = self._draining_with_values(n=1)
        (ident,) = originals
        config = self._cfg()
        replacement = secret_values.seal(config, "changed-concurrently")
        real_unseal = secret_values.unseal

        def racing(cfg, value):
            out = real_unseal(cfg, value)
            LLMSecret._get_collection().update_one({"_id": ident}, {"$set": {"api_key": replacement}})
            return out

        with mock.patch.object(secret_values, "unseal", side_effect=racing):
            result = SecretMigration.move_back(pytest.w8, OWNER)
        assert result["moved"] == 0 and result["removed"] is False and result["remaining"] == 1
        stored = LLMSecret._get_collection().find_one({"_id": ident})["api_key"]
        assert stored == replacement

    def test_move_back_needs_admin_and_draining(self):
        with pytest.raises(AppException, match="Only an admin"):
            SecretMigration.move_back(pytest.w8, STRANGER)
        CustomerKmsProcessor.cancel_removal(pytest.w8, OWNER)
        with pytest.raises(AppException, match="only available while"):
            SecretMigration.move_back(pytest.w8, OWNER)

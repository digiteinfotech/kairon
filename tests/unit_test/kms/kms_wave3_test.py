import json
import os

import pytest
from google.api_core import exceptions as gexc
from mongoengine import connect
from cryptography.fernet import Fernet, InvalidToken
from pydantic import ValidationError as PydanticValidationError

os.environ["system_file"] = "./tests/testing_data/system.yaml"

from kairon.api.models import CustomerKmsConfigRequest, CustomerKmsConfigChangeRequest
from kairon.exceptions import AppException
from kairon.shared.account.data_objects import Account
from kairon.shared.data.audit.data_objects import AuditLogData
from kairon.shared.kms import envelope
from kairon.shared.kms.constants import KmsErrorCategory as C
from kairon.shared.kms.data_objects import CustomerKmsConfig
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.kms.processor import CustomerKmsProcessor
from kairon.shared.utils import Utility

GCP_KEY = "projects/p1/locations/global/keyRings/ring1/cryptoKeys/key1"
IDENTITY = "kairon-access@customer-project.iam.gserviceaccount.com"
OWNER = "wave3_owner@example.com"


class TestWave3:
    @pytest.fixture(autouse=True, scope="class")
    def setup(self):
        Utility.load_environment()
        connect(**Utility.mongoengine_connection(Utility.environment["database"]["url"]))
        Account.objects(user=OWNER).delete()
        pytest.w3_account = Account(name="w3", user=OWNER).save().id
        CustomerKmsConfig.objects(account=pytest.w3_account).delete()
        AuditLogData.objects(entity="CustomerKmsConfig").delete()
        yield
        CustomerKmsConfig.objects(account=pytest.w3_account).delete()
        Account.objects(user=OWNER).delete()

    def _audit(self):
        return list(
            AuditLogData.objects(entity="CustomerKmsConfig", attributes__match={"key": "account", "value": pytest.w3_account})
        )

    # ---- T-010 validate on save ----
    def test_failed_check_rejects_with_one_category_and_stores_nothing(self, kms_backend):
        for exc, category in [
            (gexc.PermissionDenied("x"), C.access_denied),
            (gexc.NotFound("x"), C.key_not_found),
            (gexc.FailedPrecondition("x"), C.key_disabled_or_deleted),
            (gexc.ServiceUnavailable("x"), C.provider_unreachable),
        ]:
            kms_backend.failure = exc
            with pytest.raises(CustomerKeyError) as err:
                CustomerKmsProcessor.create_config(pytest.w3_account, OWNER, "gcp", GCP_KEY, IDENTITY)
            assert err.value.category == category
        kms_backend.failure = None
        assert CustomerKmsConfig.objects(account=pytest.w3_account).count() == 0

    # ---- T-008 + T-010 passing check stores; audit ----
    def test_passing_check_stores_and_probe_is_not_persisted(self, kms_backend):
        config = CustomerKmsProcessor.create_config(pytest.w3_account, OWNER, "gcp", GCP_KEY, IDENTITY)
        assert config.id is not None
        assert kms_backend.calls == ["encrypt", "decrypt"]
        stored = json.dumps(CustomerKmsConfig.objects(account=pytest.w3_account).first().to_mongo().to_dict(), default=str)
        probe_dump = json.dumps([a.to_mongo().to_dict() for a in self._audit()], default=str)
        # nothing besides the configuration fields reaches the database or audit
        assert set(CustomerKmsConfig.objects(account=pytest.w3_account).first().to_mongo().keys()) == {
            "_id", "account", "provider", "key_identifier", "customer_identity", "state", "user", "timestamp",
        }
        assert "K:" not in stored and "K:" not in probe_dump

    def test_each_create_change_remove_adds_one_audit_entry(self):
        base = len(self._audit())
        assert base == 1
        entry = self._audit()[0]
        assert entry.action == "save" and entry.user == OWNER
        assert {"key": "account", "value": pytest.w3_account} == {
            "key": entry.attributes[0]["key"], "value": entry.attributes[0]["value"]
        }
        CustomerKmsProcessor.change_config(
            pytest.w3_account, OWNER, customer_identity="other@customer-project.iam.gserviceaccount.com"
        )
        assert len(self._audit()) == base + 1
        assert sorted(a.action for a in self._audit()) == ["save", "update"]

    def test_failed_change_check_keeps_previous_configuration(self, kms_backend):
        kms_backend.failure = gexc.PermissionDenied("x")
        with pytest.raises(CustomerKeyError):
            CustomerKmsProcessor.change_config(
                pytest.w3_account, OWNER, customer_identity="third@customer-project.iam.gserviceaccount.com"
            )
        kms_backend.failure = None
        config = CustomerKmsProcessor.get_config(pytest.w3_account)
        assert config.customer_identity == "other@customer-project.iam.gserviceaccount.com"
        assert len(self._audit()) == 2

    # ---- T-009 no credentials; identity shown ----
    @pytest.mark.parametrize(
        "field",
        ["access_key", "aws_secret_access_key", "private_key", "credentials_json", "service_account_json", "password", "token", "api_key"],
    )
    def test_request_with_credential_field_is_rejected(self, field):
        body = {"provider": "gcp", "key_identifier": GCP_KEY, "customer_identity": IDENTITY, field: "abc"}
        with pytest.raises(PydanticValidationError, match="Credentials must not be sent"):
            CustomerKmsConfigRequest(**body)
        with pytest.raises(PydanticValidationError, match="Credentials must not be sent"):
            CustomerKmsConfigChangeRequest(**{field: "abc"})

    def test_unknown_field_is_rejected_too(self):
        with pytest.raises(PydanticValidationError):
            CustomerKmsConfigRequest(provider="gcp", key_identifier=GCP_KEY, customer_identity=IDENTITY, bot="b1")

    def test_stored_configuration_has_no_credential_field(self):
        stored = CustomerKmsConfig.objects(account=pytest.w3_account).first().to_mongo().to_dict()
        for name in stored:
            assert not any(w in name for w in ("secret", "private", "credential", "password", "token", "access_key"))

    def test_view_shows_kairon_identity_to_authorize(self):
        original = Utility.environment.get("customer_kms")
        Utility.environment["customer_kms"] = {
            "kairon_gcp_service_account": "kairon@kairon-prod.iam.gserviceaccount.com",
            "kairon_aws_principal": "arn:aws:iam::999999999999:role/kairon",
        }
        try:
            view = CustomerKmsProcessor.view_config(pytest.w3_account)
            assert view["kairon_identity"] == "kairon@kairon-prod.iam.gserviceaccount.com"
            assert "kairon_identities" not in view
            assert CustomerKmsProcessor.kairon_identities()["aws"] == "arn:aws:iam::999999999999:role/kairon"
        finally:
            Utility.environment["customer_kms"] = original

    def test_view_without_configuration_lists_identities_to_authorize(self):
        view = CustomerKmsProcessor.view_config(999999)
        assert view["configured"] is False and set(view["kairon_identities"]) == {"gcp", "aws"}

    # ---- T-011 envelope encrypt ----
    def test_encrypted_value_is_ciphertext_only(self):
        config = CustomerKmsProcessor.get_config(pytest.w3_account)
        secret = "sk-very-secret-value-123"
        blob = envelope.encrypt_secret(config, secret)
        assert isinstance(blob, bytes) and secret.encode() not in blob and blob != secret.encode()
        assert envelope.decrypt_secret(config, blob) == secret

    def test_each_encryption_uses_a_fresh_data_key(self):
        config = CustomerKmsProcessor.get_config(pytest.w3_account)
        assert envelope.encrypt_secret(config, "same") != envelope.encrypt_secret(config, "same")

    def test_legacy_key_cannot_decrypt(self):
        config = CustomerKmsProcessor.get_config(pytest.w3_account)
        blob = envelope.encrypt_secret(config, "value")
        with pytest.raises((InvalidToken, ValueError, TypeError)):
            Fernet(Utility.environment["security"]["fernet_key"].encode()).decrypt(blob)

    def test_unrecoverable_once_access_is_revoked(self, kms_backend):
        config = CustomerKmsProcessor.get_config(pytest.w3_account)
        blob = envelope.encrypt_secret(config, "value")
        kms_backend.failure = gexc.PermissionDenied("revoked")
        with pytest.raises(CustomerKeyError) as err:
            envelope.decrypt_secret(config, blob)
        assert err.value.category == C.access_denied
        kms_backend.failure = None
        assert envelope.decrypt_secret(config, blob) == "value"

    def test_encrypt_failure_is_one_category_without_plaintext(self, kms_backend):
        config = CustomerKmsProcessor.get_config(pytest.w3_account)
        kms_backend.failure = gexc.ServiceUnavailable("secret-in-provider-message")
        with pytest.raises(CustomerKeyError) as err:
            envelope.encrypt_secret(config, "plain-value-xyz")
        kms_backend.failure = None
        assert err.value.category == C.provider_unreachable
        assert "plain-value-xyz" not in str(err.value) and "secret-in-provider-message" not in str(err.value)

    def test_remove_by_admin_adds_audit_entry(self):
        before = len(self._audit())
        CustomerKmsProcessor.remove_config(pytest.w3_account, OWNER)
        entries = self._audit()
        assert len(entries) == before + 1
        assert sorted(a.action for a in entries) == ["delete", "save", "update"]
        assert [a.user for a in entries if a.action == "delete"] == [OWNER]

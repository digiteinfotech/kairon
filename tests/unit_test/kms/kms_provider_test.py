import os
from types import SimpleNamespace
from unittest import mock

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from google.api_core import exceptions as gexc
from google.auth import exceptions as gauth

os.environ["system_file"] = "./tests/testing_data/system.yaml"

from kairon.shared.kms import provider
from kairon.shared.kms.constants import KmsErrorCategory as C
from kairon.shared.kms.exceptions import CustomerKeyError

GCP_KEY = "projects/p1/locations/global/keyRings/ring1/cryptoKeys/key1"
AWS_KEY = "arn:aws:kms:eu-west-1:123456789012:key/1234abcd-12ab-34cd-56ef-1234567890ab"
GCP_ID = "access@customer.iam.gserviceaccount.com"
AWS_ID = "arn:aws:iam::123456789012:role/kairon-access"


def _aws_error(code):
    return ClientError({"Error": {"Code": code, "Message": "secret-in-message"}}, "Decrypt")


class FakeGcp:
    """Reversible stand-in for a KMS key."""

    def __init__(self):
        self.requests = []

    def encrypt(self, request):
        self.requests.append(("encrypt", request))
        return SimpleNamespace(ciphertext=b"G:" + request["plaintext"][::-1])

    def decrypt(self, request):
        self.requests.append(("decrypt", request))
        return SimpleNamespace(plaintext=request["ciphertext"][2:][::-1])


class FakeAws:
    def __init__(self):
        self.calls = []

    def encrypt(self, **kw):
        self.calls.append(("encrypt", kw))
        return {"CiphertextBlob": b"A:" + kw["Plaintext"][::-1]}

    def decrypt(self, **kw):
        self.calls.append(("decrypt", kw))
        return {"Plaintext": kw["CiphertextBlob"][2:][::-1]}


class TestProviderAccess:
    def test_build_selects_provider(self):
        assert isinstance(provider.build_remote_aead("gcp", GCP_KEY, GCP_ID), provider.GcpRemoteAead)
        assert isinstance(provider.build_remote_aead("aws", AWS_KEY, AWS_ID), provider.AwsRemoteAead)
        with pytest.raises(CustomerKeyError) as err:
            provider.build_remote_aead("azure", "k", "i")
        assert err.value.category == C.configuration_mismatch

    def test_gcp_round_trip_and_key_name(self):
        fake = FakeGcp()
        with mock.patch.object(provider, "_gcp_client", return_value=fake) as factory:
            aead = provider.build_remote_aead("gcp", GCP_KEY, GCP_ID)
            ct = aead.encrypt(b"dek-bytes", b"")
            assert aead.decrypt(ct, b"") == b"dek-bytes"
        factory.assert_called_with(GCP_ID)
        assert all(r["name"] == GCP_KEY for _, r in fake.requests)
        assert "additional_authenticated_data" not in fake.requests[0][1]

    def test_gcp_associated_data_forwarded(self):
        fake = FakeGcp()
        with mock.patch.object(provider, "_gcp_client", return_value=fake):
            provider.build_remote_aead("gcp", GCP_KEY, GCP_ID).encrypt(b"x", b"acct-1")
        assert fake.requests[0][1]["additional_authenticated_data"] == b"acct-1"

    def test_aws_round_trip_region_and_context(self):
        fake = FakeAws()
        with mock.patch.object(provider, "_aws_kms_client", return_value=fake) as factory:
            aead = provider.build_remote_aead("aws", AWS_KEY, AWS_ID)
            ct = aead.encrypt(b"dek-bytes", b"acct-1")
            assert aead.decrypt(ct, b"acct-1") == b"dek-bytes"
        factory.assert_called_with(AWS_ID, "eu-west-1")
        assert all(kw["KeyId"] == AWS_KEY for _, kw in fake.calls)
        assert "EncryptionContext" in fake.calls[0][1]

    def test_gcp_client_impersonates_customer_service_account(self):
        with mock.patch("google.auth.default", return_value=("kairon-creds", "proj")), \
                mock.patch("google.auth.impersonated_credentials.Credentials", return_value="imp") as imp, \
                mock.patch("google.cloud.kms_v1.KeyManagementServiceClient") as client:
            provider._gcp_client(GCP_ID)
        assert imp.call_args.kwargs["source_credentials"] == "kairon-creds"
        assert imp.call_args.kwargs["target_principal"] == GCP_ID
        client.assert_called_once_with(credentials="imp")

    def test_aws_client_assumes_customer_role_and_uses_temporary_credentials(self):
        sts = mock.Mock()
        sts.assume_role.return_value = {
            "Credentials": {"AccessKeyId": "AK", "SecretAccessKey": "SK", "SessionToken": "ST"}
        }
        made = {}

        def fake_client(name, **kw):
            if name == "sts":
                return sts
            made.update(kw)
            return "kms-client"

        with mock.patch("boto3.client", side_effect=fake_client):
            assert provider._aws_kms_client(AWS_ID, "eu-west-1") == "kms-client"
        assert sts.assume_role.call_args.kwargs["RoleArn"] == AWS_ID
        assert made == {
            "region_name": "eu-west-1",
            "aws_access_key_id": "AK",
            "aws_secret_access_key": "SK",
            "aws_session_token": "ST",
        }

    @pytest.mark.parametrize(
        "exc,category",
        [
            (_aws_error("AccessDeniedException"), C.access_denied),
            (_aws_error("UnrecognizedClientException"), C.access_denied),
            (_aws_error("NotFoundException"), C.key_not_found),
            (_aws_error("DisabledException"), C.key_disabled_or_deleted),
            (_aws_error("KMSInvalidStateException"), C.key_disabled_or_deleted),
            (_aws_error("InvalidCiphertextException"), C.integrity_failure),
            (_aws_error("SomethingNew"), C.provider_unreachable),
            (EndpointConnectionError(endpoint_url="https://kms"), C.provider_unreachable),
            (gexc.PermissionDenied("secret-in-message"), C.access_denied),
            (gexc.Unauthenticated("x"), C.access_denied),
            (gauth.RefreshError("x"), C.access_denied),
            (gexc.NotFound("x"), C.key_not_found),
            (gexc.FailedPrecondition("x"), C.key_disabled_or_deleted),
            (gexc.InvalidArgument("x"), C.integrity_failure),
            (gexc.ServiceUnavailable("x"), C.provider_unreachable),
            (gexc.DeadlineExceeded("x"), C.provider_unreachable),
            (ConnectionError("x"), C.provider_unreachable),
        ],
    )
    @pytest.mark.parametrize("op", ["encrypt", "decrypt"])
    @pytest.mark.parametrize("prov", ["gcp", "aws"])
    def test_every_provider_failure_maps_to_exactly_one_category(self, prov, op, exc, category):
        client = mock.Mock()
        getattr(client, op).side_effect = exc
        factory = "_gcp_client" if prov == "gcp" else "_aws_kms_client"
        key, ident = (GCP_KEY, GCP_ID) if prov == "gcp" else (AWS_KEY, AWS_ID)
        aead = provider.build_remote_aead(prov, key, ident)
        with mock.patch.object(provider, factory, return_value=client):
            with pytest.raises(CustomerKeyError) as err:
                getattr(aead, op)(b"payload-secret", b"")
        assert err.value.category == category
        assert "secret-in-message" not in str(err.value)
        assert "payload-secret" not in str(err.value)
        assert err.value.__cause__ is None and err.value.__suppress_context__

    def test_client_construction_failure_is_mapped(self):
        aead = provider.build_remote_aead("gcp", GCP_KEY, GCP_ID)
        with mock.patch.object(provider, "_gcp_client", side_effect=gauth.DefaultCredentialsError("x")):
            with pytest.raises(CustomerKeyError) as err:
                aead.encrypt(b"x", b"")
        assert err.value.category == C.access_denied

    def test_assume_role_denied_is_access_denied(self):
        aead = provider.build_remote_aead("aws", AWS_KEY, AWS_ID)
        with mock.patch.object(provider, "_aws_kms_client", side_effect=_aws_error("AccessDenied")):
            with pytest.raises(CustomerKeyError) as err:
                aead.decrypt(b"x", b"")
        assert err.value.category == C.access_denied

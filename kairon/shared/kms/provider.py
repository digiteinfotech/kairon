import base64
from typing import Text

from tink import aead as tink_aead

from kairon.shared.kms.constants import KmsProvider, KmsErrorCategory
from kairon.shared.kms.exceptions import CustomerKeyError

_GCP_SCOPES = ["https://www.googleapis.com/auth/cloudkms"]
_AWS_SESSION_NAME = "kairon-customer-kms"

_AWS_CODES = {
    KmsErrorCategory.access_denied: {
        "AccessDeniedException", "AccessDenied", "UnrecognizedClientException",
        "InvalidClientTokenId", "ExpiredToken", "ExpiredTokenException",
    },
    KmsErrorCategory.key_not_found: {"NotFoundException", "NoSuchEntity"},
    KmsErrorCategory.key_disabled_or_deleted: {
        "DisabledException", "KMSInvalidStateException", "KeyUnavailableException",
    },
    KmsErrorCategory.integrity_failure: {
        "InvalidCiphertextException", "IncorrectKeyException", "InvalidKeyUsageException",
    },
}


def map_provider_error(exc: BaseException) -> KmsErrorCategory:
    """
    Map any provider or transport failure to exactly one shared category.
    The provider's message is never used, because it may echo request content.
    Anything not recognised is treated as the provider being unreachable.
    """
    from botocore.exceptions import ClientError
    from google.api_core import exceptions as gexc
    from google.auth import exceptions as gauth

    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", "")
        for category, codes in _AWS_CODES.items():
            if code in codes:
                return category
        return KmsErrorCategory.provider_unreachable
    if isinstance(exc, (gexc.PermissionDenied, gexc.Unauthenticated, gauth.DefaultCredentialsError, gauth.RefreshError)):
        return KmsErrorCategory.access_denied
    if isinstance(exc, gexc.NotFound):
        return KmsErrorCategory.key_not_found
    if isinstance(exc, gexc.FailedPrecondition):
        return KmsErrorCategory.key_disabled_or_deleted
    if isinstance(exc, gexc.InvalidArgument):
        return KmsErrorCategory.integrity_failure
    return KmsErrorCategory.provider_unreachable


def _gcp_client(customer_identity: Text):
    """KMS client acting as the customer's service account, impersonated by Kairon's own identity."""
    import google.auth
    from google.auth import impersonated_credentials
    from google.cloud import kms_v1

    source, _ = google.auth.default(scopes=_GCP_SCOPES)
    credentials = impersonated_credentials.Credentials(
        source_credentials=source, target_principal=customer_identity, target_scopes=_GCP_SCOPES
    )
    return kms_v1.KeyManagementServiceClient(credentials=credentials)


def _aws_kms_client(customer_identity: Text, region: Text):
    """KMS client using short-lived credentials of the customer's role, assumed by Kairon's own identity."""
    import boto3

    assumed = boto3.client("sts").assume_role(
        RoleArn=customer_identity, RoleSessionName=_AWS_SESSION_NAME
    )["Credentials"]
    return boto3.client(
        "kms",
        region_name=region,
        aws_access_key_id=assumed["AccessKeyId"],
        aws_secret_access_key=assumed["SecretAccessKey"],
        aws_session_token=assumed["SessionToken"],
    )


class _RemoteAead(tink_aead.Aead):
    """Key-encryption AEAD whose key never leaves the customer's KMS."""

    def __init__(self, key_identifier: Text, customer_identity: Text):
        self.key_identifier = key_identifier
        self.customer_identity = customer_identity

    def _encrypt(self, plaintext: bytes, associated_data: bytes) -> bytes:
        raise NotImplementedError

    def _decrypt(self, ciphertext: bytes, associated_data: bytes) -> bytes:
        raise NotImplementedError

    def encrypt(self, plaintext: bytes, associated_data: bytes) -> bytes:
        try:
            return self._encrypt(plaintext, associated_data)
        except CustomerKeyError:
            raise
        except Exception as exc:
            raise CustomerKeyError(map_provider_error(exc)) from None

    def decrypt(self, ciphertext: bytes, associated_data: bytes) -> bytes:
        try:
            return self._decrypt(ciphertext, associated_data)
        except CustomerKeyError:
            raise
        except Exception as exc:
            raise CustomerKeyError(map_provider_error(exc)) from None


class GcpRemoteAead(_RemoteAead):
    def _encrypt(self, plaintext, associated_data):
        client = _gcp_client(self.customer_identity)
        request = {"name": self.key_identifier, "plaintext": plaintext}
        if associated_data:
            request["additional_authenticated_data"] = associated_data
        return client.encrypt(request=request).ciphertext

    def _decrypt(self, ciphertext, associated_data):
        client = _gcp_client(self.customer_identity)
        request = {"name": self.key_identifier, "ciphertext": ciphertext}
        if associated_data:
            request["additional_authenticated_data"] = associated_data
        return client.decrypt(request=request).plaintext


class AwsRemoteAead(_RemoteAead):
    @property
    def _region(self) -> Text:
        return self.key_identifier.split(":")[3]

    @staticmethod
    def _context(associated_data: bytes) -> dict:
        if not associated_data:
            return {}
        return {"EncryptionContext": {"ad": base64.b64encode(associated_data).decode()}}

    def _encrypt(self, plaintext, associated_data):
        client = _aws_kms_client(self.customer_identity, self._region)
        return client.encrypt(
            KeyId=self.key_identifier, Plaintext=plaintext, **self._context(associated_data)
        )["CiphertextBlob"]

    def _decrypt(self, ciphertext, associated_data):
        client = _aws_kms_client(self.customer_identity, self._region)
        return client.decrypt(
            KeyId=self.key_identifier, CiphertextBlob=ciphertext, **self._context(associated_data)
        )["Plaintext"]


def build_remote_aead(provider: Text, key_identifier: Text, customer_identity: Text) -> tink_aead.Aead:
    if provider == KmsProvider.gcp.value:
        return GcpRemoteAead(key_identifier, customer_identity)
    if provider == KmsProvider.aws.value:
        return AwsRemoteAead(key_identifier, customer_identity)
    raise CustomerKeyError(KmsErrorCategory.configuration_mismatch)

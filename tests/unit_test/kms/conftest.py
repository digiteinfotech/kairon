import hashlib
from types import SimpleNamespace
from unittest import mock

import pytest
from google.api_core import exceptions as gexc


class FakeKmsBackend:
    """
    In-memory stand-in for the customer's KMS, shared by the GCP and AWS clients.
    The ciphertext binds the associated data, like a real KMS does.
    """

    def __init__(self):
        self.failure = None
        self.calls = []
        self.plaintexts = []

    @staticmethod
    def _tag(aad):
        return hashlib.sha256(aad or b"").digest()[:4]

    def _check(self, op):
        self.calls.append(op)
        if self.failure is not None:
            raise self.failure

    def _encrypt(self, plaintext, aad):
        self.plaintexts.append(plaintext)
        return b"K:" + self._tag(aad) + plaintext[::-1]

    def _decrypt(self, ciphertext, aad):
        if not ciphertext.startswith(b"K:") or ciphertext[2:6] != self._tag(aad):
            raise gexc.InvalidArgument("bad ciphertext")
        return ciphertext[6:][::-1]

    # GCP shape
    def encrypt(self, request=None, **kw):
        self._check("encrypt")
        if request is not None:
            ct = self._encrypt(request["plaintext"], request.get("additional_authenticated_data"))
            return SimpleNamespace(ciphertext=ct)
        aad = kw.get("EncryptionContext", {}).get("ad")
        return {"CiphertextBlob": self._encrypt(kw["Plaintext"], aad and aad.encode())}

    def decrypt(self, request=None, **kw):
        self._check("decrypt")
        if request is not None:
            pt = self._decrypt(request["ciphertext"], request.get("additional_authenticated_data"))
            return SimpleNamespace(plaintext=pt)
        aad = kw.get("EncryptionContext", {}).get("ad")
        return {"Plaintext": self._decrypt(kw["CiphertextBlob"], aad and aad.encode())}


@pytest.fixture(autouse=True, scope="class")
def _kms_patch(request):
    backend = FakeKmsBackend()
    if request.module.__name__.endswith("kms_provider_test"):
        # provider tests exercise the real client factories with their own mocks
        yield backend
        return
    with mock.patch("kairon.shared.kms.provider._gcp_client", return_value=backend), \
            mock.patch("kairon.shared.kms.provider._aws_kms_client", return_value=backend):
        yield backend


@pytest.fixture(autouse=True)
def kms_backend(_kms_patch):
    _kms_patch.failure = None
    _kms_patch.calls.clear()
    _kms_patch.plaintexts.clear()
    return _kms_patch

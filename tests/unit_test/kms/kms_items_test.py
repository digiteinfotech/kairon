import base64
import json
import os
from datetime import datetime
from unittest import mock

import pytest
from cryptography.fernet import Fernet
from google.api_core import exceptions as gexc
from loguru import logger
from mongoengine import connect

os.environ["system_file"] = "./tests/testing_data/system.yaml"

from kairon.exceptions import AppException
from kairon.shared.kms import envelope
from kairon.shared.kms.constants import KmsErrorCategory as C, CURRENT_SCHEME
from kairon.shared.kms.data_objects import KmsManager
from kairon.shared.kms.exceptions import CustomerKeyError
from kairon.shared.kms.processor import KmsManagerProcessor as P
from kairon.shared.utils import Utility
from tests.unit_test.kms.helpers import World, audit_entries, GCP_KEY, GCP_KEY_2, IDENTITY, IDENTITY_2

SECRET = "sk-items-plaintext-7f3a"


def _raw(bot):
    return KmsManager._get_collection().find_one({"bot": bot})


def _item(bot, llm_type, field):
    return next(i for i in _raw(bot)["secrets"] if i["llm_type"] == llm_type and i["field"] == field)


def _flip(blob: bytes, i: int) -> bytes:
    return blob[:i] + bytes([blob[i] ^ 0x01]) + blob[i + 1:]


class TestItems:
    @pytest.fixture(autouse=True, scope="class")
    def setup(self):
        Utility.load_environment()
        connect(**Utility.mongoengine_connection(Utility.environment["database"]["url"]))
        pytest.i = World("i1")
        pytest.i.cleanup()
        pytest.i_bot, pytest.i_account = pytest.i.make_bot("a")
        pytest.i_bot_y, _ = pytest.i.make_bot("b")  # same account
        pytest.i_other_bot, pytest.i_other_account = pytest.i.make_bot("c", account_user="i1_other@example.com", admin="i1_other@example.com")
        yield
        pytest.i.cleanup()

    def entry(self, bot):
        return P.get_entry(bot)

    def read(self, bot, llm_type, field):
        entry = self.entry(bot)
        item = next(i for i in entry.secrets if i.llm_type == llm_type and i.field == field)
        return envelope.decrypt_item(entry, item)

    # ---- T-012 add / replace ----
    def test_add_without_a_key_setup_is_rejected_and_nothing_stored(self):
        with pytest.raises(AppException, match="No key setup") as err:
            P.put_item(pytest.i_bot, pytest.i.owner, "openai", "api_key", SECRET)
        assert not isinstance(err.value, CustomerKeyError)
        assert _raw(pytest.i_bot) is None

    def test_add_stores_ciphertext_scheme_fingerprint_and_timestamp(self):
        for bot, account, key in ((pytest.i_bot, pytest.i_account, GCP_KEY), (pytest.i_bot_y, pytest.i_account, GCP_KEY),
                                  (pytest.i_other_bot, pytest.i_other_account, GCP_KEY)):
            P.create_entry(bot, pytest.i.owner if bot != pytest.i_other_bot else "i1_other@example.com", "gcp", key, IDENTITY)
        P.put_item(pytest.i_bot, pytest.i.owner, "openai", "api_key", SECRET)
        item = _item(pytest.i_bot, "openai", "api_key")
        assert item["scheme"] == CURRENT_SCHEME == "envelope-aes256gcm-v1"
        assert item["key_fingerprint"] == envelope.key_fingerprint("gcp", GCP_KEY)
        assert isinstance(item["updated_on"], datetime)
        assert set(item) == {"llm_type", "field", "ciphertext", "scheme", "key_fingerprint", "updated_on"}
        assert SECRET not in json.dumps(_raw(pytest.i_bot), default=str)
        assert item["ciphertext"] != SECRET
        assert self.read(pytest.i_bot, "openai", "api_key") == SECRET

    def test_same_plaintext_gives_different_ciphertexts(self):
        P.put_item(pytest.i_bot, pytest.i.owner, "anthropic", "api_key", SECRET)
        assert _item(pytest.i_bot, "anthropic", "api_key")["ciphertext"] != _item(pytest.i_bot, "openai", "api_key")["ciphertext"]
        entry = self.entry(pytest.i_bot)
        a = envelope.encrypt_item(entry, "openai", "api_key", SECRET).ciphertext
        b = envelope.encrypt_item(entry, "openai", "api_key", SECRET).ciphertext
        assert a != b

    def test_api_key_and_token_for_one_llm_type_coexist_with_one_item_per_pair(self):
        P.put_item(pytest.i_bot, pytest.i.owner, "openai", "token", "tok-1")
        pairs = [(i["llm_type"], i["field"]) for i in _raw(pytest.i_bot)["secrets"]]
        assert ("openai", "api_key") in pairs and ("openai", "token") in pairs
        assert len(pairs) == len(set(pairs))

    @pytest.mark.parametrize("llm_type,field,value", [("", "api_key", "v"), ("openai", "password", "v"), ("openai", "api_key", ""), ("openai", "api_key", "  ")])
    def test_invalid_item_is_rejected_with_a_plain_error(self, llm_type, field, value):
        before = _raw(pytest.i_bot)
        with pytest.raises(AppException) as err:
            P.put_item(pytest.i_bot, pytest.i.owner, llm_type, field, value)
        assert not isinstance(err.value, CustomerKeyError)
        assert _raw(pytest.i_bot) == before

    # ---- T-013 replace semantics ----
    def test_replace_leaves_one_item_with_new_value_and_newer_timestamp_and_others_untouched(self):
        before = {(i["llm_type"], i["field"]): i for i in _raw(pytest.i_bot)["secrets"]}
        P.put_item(pytest.i_bot, pytest.i.owner, "openai", "api_key", "replacement-value")
        after = {(i["llm_type"], i["field"]): i for i in _raw(pytest.i_bot)["secrets"]}
        assert len(after) == len(before) == len(_raw(pytest.i_bot)["secrets"])
        assert self.read(pytest.i_bot, "openai", "api_key") == "replacement-value"
        assert after[("openai", "api_key")]["updated_on"] > before[("openai", "api_key")]["updated_on"]
        for pair in before:
            if pair != ("openai", "api_key"):
                assert after[pair]["ciphertext"] == before[pair]["ciphertext"]
                assert after[pair]["scheme"] == before[pair]["scheme"]

    # ---- T-014 failed save ----
    @pytest.mark.parametrize(
        "exc,category",
        [(gexc.ServiceUnavailable("x"), C.provider_unreachable), (gexc.PermissionDenied("x"), C.access_denied),
         (gexc.FailedPrecondition("x"), C.key_disabled_or_deleted)],
    )
    def test_kms_failure_during_save_writes_nothing_and_reports_one_category(self, kms_backend, exc, category):
        before = _raw(pytest.i_bot)
        kms_backend.failure = exc
        with mock.patch.object(Utility, "encrypt_message", side_effect=AssertionError("legacy fallback")):
            with pytest.raises(CustomerKeyError) as err:
                P.put_item(pytest.i_bot, pytest.i.owner, "openai", "api_key", "never-stored")
        assert err.value.category == category
        assert _raw(pytest.i_bot) == before
        assert "never-stored" not in json.dumps(_raw(pytest.i_bot), default=str)

    # ---- T-015 delete ----
    def test_deleting_the_last_item_leaves_the_entry_active_with_its_setup(self):
        P.create_entry(pytest.i_bot_y, pytest.i.owner, "gcp", GCP_KEY, IDENTITY) if P.get_entry(pytest.i_bot_y) is None else None
        P.put_item(pytest.i_bot_y, pytest.i.owner, "openai", "api_key", "only")
        P.delete_item(pytest.i_bot_y, pytest.i.owner, "openai", "api_key")
        entry = P.get_entry(pytest.i_bot_y)
        assert entry is not None and entry.status == "active" and entry.secrets == []
        assert (entry.provider, entry.key_identifier, entry.customer_identity) == ("gcp", GCP_KEY, IDENTITY)
        with pytest.raises(AppException, match="Secret item not found"):
            P.delete_item(pytest.i_bot_y, pytest.i.owner, "openai", "api_key")

    # ---- T-019 item audit ----
    def test_each_item_action_is_audited_once_with_field_user_and_no_values(self):
        items = [a for a in audit_entries(pytest.i_bot_y) if a.data["event"].startswith("item_")]
        assert sorted(a.data["event"] for a in items) == ["item_added", "item_deleted"]
        for a in items:
            assert a.data["llm_type"] == "openai" and a.data["field"] == "api_key" and a.user == pytest.i.owner
            keys = {x["key"]: x["value"] for x in a.attributes}
            assert keys["bot"] == pytest.i_bot_y and keys["account"] == pytest.i_account
        dump = json.dumps([a.to_mongo().to_dict() for a in audit_entries(pytest.i_bot)], default=str)
        assert SECRET not in dump and "replacement-value" not in dump
        for i in _raw(pytest.i_bot)["secrets"]:
            assert i["ciphertext"] not in dump

    # ---- T-020 customer-key-only protection ----
    def test_no_kairon_held_key_decrypts_an_item(self):
        blob = base64.urlsafe_b64decode(_item(pytest.i_bot, "openai", "api_key")["ciphertext"])
        with pytest.raises(Exception):
            Fernet(Utility.environment["security"]["fernet_key"].encode()).decrypt(blob)
        with pytest.raises(Exception):
            Utility.decrypt_message(_item(pytest.i_bot, "openai", "api_key")["ciphertext"])

    def test_with_access_revoked_nothing_recovers_the_plaintext(self, kms_backend):
        kms_backend.failure = gexc.PermissionDenied("revoked")
        for _ in range(3):
            with pytest.raises(CustomerKeyError) as err:
                self.read(pytest.i_bot, "openai", "api_key")
            assert err.value.category == C.access_denied

    # ---- T-021 per-use decrypt ----
    def test_every_use_makes_its_own_decrypt_call_and_nothing_is_cached(self, kms_backend):
        kms_backend.calls.clear()
        assert self.read(pytest.i_bot, "openai", "api_key") == "replacement-value"
        assert self.read(pytest.i_bot, "openai", "api_key") == "replacement-value"
        assert kms_backend.calls == ["decrypt", "decrypt"]
        kms_backend.failure = gexc.ServiceUnavailable("x")
        with pytest.raises(CustomerKeyError):
            self.read(pytest.i_bot, "openai", "api_key")  # no earlier plaintext is reused

    def test_decrypted_value_is_not_in_logs_database_or_module_state(self):
        sink = []
        handler = logger.add(lambda m: sink.append(str(m)), level="DEBUG")
        try:
            assert self.read(pytest.i_bot, "openai", "api_key") == "replacement-value"
        finally:
            logger.remove(handler)
        assert "replacement-value" not in "".join(sink)
        assert "replacement-value" not in json.dumps(_raw(pytest.i_bot), default=str)
        for module in (envelope, P.__module__ and __import__("kairon.shared.kms.processor", fromlist=["x"])):
            assert not any(isinstance(v, (str, bytes)) and b"replacement-value" in (v if isinstance(v, bytes) else v.encode())
                           for v in vars(module).values())

    # ---- T-022 hygiene ----
    def test_plaintext_and_ciphertext_stay_out_of_errors_logs_and_audit(self, kms_backend):
        sink = []
        handler = logger.add(lambda m: sink.append(str(m)), level="DEBUG")
        hygiene = "hygiene-plaintext-91bd"
        try:
            P.put_item(pytest.i_bot, pytest.i.owner, "hygiene", "api_key", hygiene)
            cipher = _item(pytest.i_bot, "hygiene", "api_key")["ciphertext"]
            kms_backend.failure = gexc.PermissionDenied(f"echo {hygiene}")
            errors = []
            for call in (lambda: self.read(pytest.i_bot, "hygiene", "api_key"),
                         lambda: P.put_item(pytest.i_bot, pytest.i.owner, "hygiene", "api_key", hygiene)):
                with pytest.raises(CustomerKeyError) as err:
                    call()
                errors.append(str(err.value))
            kms_backend.failure = None
            P.delete_item(pytest.i_bot, pytest.i.owner, "hygiene", "api_key")
        finally:
            logger.remove(handler)
        audit = json.dumps([a.to_mongo().to_dict() for a in audit_entries(pytest.i_bot)], default=str)
        for text in ("".join(sink), audit, *errors):
            assert hygiene not in text and cipher not in text

    # ---- T-023 / T-024 / T-025 ----
    def test_entry_with_two_format_versions_reads_each_item_correctly(self):
        entry = self.entry(pytest.i_bot)
        v1 = next(i for i in entry.secrets if i.llm_type == "anthropic")
        v2 = envelope.encrypt_item(entry, "future", "api_key", "v2-secret")
        v2.scheme = "envelope-aes256gcm-v2"
        with mock.patch.dict(envelope._DECRYPTORS, {"envelope-aes256gcm-v2": envelope._decrypt_v1}):
            assert envelope.decrypt_item(entry, v1) == SECRET
            assert envelope.decrypt_item(entry, v2) == "v2-secret"

    def test_reader_chooses_the_decrypt_path_from_the_items_scheme_alone(self):
        entry = self.entry(pytest.i_bot)
        item = envelope.encrypt_item(entry, "future", "api_key", "x")
        with mock.patch.dict(envelope._DECRYPTORS, {CURRENT_SCHEME: lambda e, i, c: "via-v1-path"}):
            assert envelope.decrypt_item(entry, item) == "via-v1-path"

    def test_unknown_scheme_fails_with_integrity_failure_and_no_plaintext(self):
        entry = self.entry(pytest.i_bot)
        item = envelope.encrypt_item(entry, "future", "api_key", "x")
        item.scheme = "envelope-aes256gcm-v99"
        with pytest.raises(CustomerKeyError) as err:
            envelope.decrypt_item(entry, item)
        assert err.value.category == C.integrity_failure

    def test_tampered_fingerprint_fails_with_configuration_mismatch_and_no_plaintext(self, kms_backend):
        entry = self.entry(pytest.i_bot)
        item = next(i for i in entry.secrets if i.llm_type == "anthropic")
        item.key_fingerprint = "000000000000"
        kms_backend.calls.clear()
        with pytest.raises(CustomerKeyError) as err:
            envelope.decrypt_item(entry, item)
        assert err.value.category == C.configuration_mismatch and kms_backend.calls == []

    def test_identity_only_change_keeps_items_readable(self):
        P.change_setup(pytest.i_bot, pytest.i.owner, customer_identity=IDENTITY_2)
        assert self.read(pytest.i_bot, "anthropic", "api_key") == SECRET
        assert _item(pytest.i_bot, "anthropic", "api_key")["key_fingerprint"] == envelope.key_fingerprint("gcp", GCP_KEY)

    # ---- T-026 integrity binding ----
    def test_ciphertext_for_another_account_bot_or_entry_fails_with_a_category(self):
        entry_x = self.entry(pytest.i_bot)
        item = next(i for i in entry_x.secrets if i.llm_type == "anthropic")
        for target in (pytest.i_other_bot, pytest.i_bot_y):  # other account, same account other bot
            entry_y = self.entry(target)
            with pytest.raises(CustomerKeyError) as err:
                envelope.decrypt_item(entry_y, item)
            assert err.value.category in set(C)
        entry_y = self.entry(pytest.i_bot_y)
        entry_y.secrets.append(item)  # copied into another bot's entry
        with pytest.raises(CustomerKeyError) as err:
            envelope.decrypt_item(entry_y, item)
        assert err.value.category in set(C)

    def test_every_modified_byte_fails_with_integrity_failure(self):
        entry = self.entry(pytest.i_bot)
        item = next(i for i in entry.secrets if i.llm_type == "anthropic")
        blob = base64.urlsafe_b64decode(item.ciphertext)
        for n in range(len(blob)):
            bad = type(item)(llm_type=item.llm_type, field=item.field, scheme=item.scheme,
                             key_fingerprint=item.key_fingerprint,
                             ciphertext=base64.urlsafe_b64encode(_flip(blob, n)).decode())
            with pytest.raises(CustomerKeyError) as err:
                envelope.decrypt_item(entry, bad)
            assert err.value.category == C.integrity_failure, n

    def test_malformed_ciphertext_encoding_fails_with_integrity_failure(self):
        entry = self.entry(pytest.i_bot)
        item = envelope.encrypt_item(entry, "x", "api_key", "v")
        for bad in ("@@@not-base64@@@", "", "AAAA"):
            item.ciphertext = bad
            with pytest.raises(CustomerKeyError) as err:
                envelope.decrypt_item(entry, item)
            assert err.value.category == C.integrity_failure

    # ---- T-027 fail closed ----
    @pytest.mark.parametrize(
        "exc,category",
        [(gexc.ServiceUnavailable("x"), C.provider_unreachable), (gexc.PermissionDenied("x"), C.access_denied),
         (gexc.FailedPrecondition("x"), C.key_disabled_or_deleted), (gexc.NotFound("x"), C.key_not_found)],
    )
    def test_decrypt_fails_closed_with_exactly_one_category(self, kms_backend, exc, category):
        kms_backend.failure = exc
        with mock.patch.object(Utility, "decrypt_message", side_effect=AssertionError("legacy fallback")):
            with pytest.raises(CustomerKeyError) as err:
                self.read(pytest.i_bot, "anthropic", "api_key")
        assert err.value.category == category
        assert SECRET not in str(err.value)
        assert sum(c.value in str(err.value) for c in C) == 1

    def test_operations_not_needing_the_secret_succeed_during_failure(self, kms_backend):
        kms_backend.failure = gexc.ServiceUnavailable("x")
        assert P.view_entry(pytest.i_bot, pytest.i.owner)["configured"] is True
        assert P.get_entry(pytest.i_bot) is not None

    # ---- T-029 validation sweep ----
    def test_validation_errors_are_plain_and_carry_no_category(self):
        cases = [
            lambda: P.put_item(pytest.i_bot, pytest.i.stranger, "openai", "api_key", "v"),
            lambda: P.create_entry(pytest.i_bot, pytest.i.owner, "azure", GCP_KEY, IDENTITY),
            lambda: P.create_entry(pytest.i_bot, pytest.i.owner, "gcp", "bad", IDENTITY),
            lambda: P.change_setup(pytest.i_bot, pytest.i.owner, key_identifier=GCP_KEY_2),
        ]
        for case in cases:
            with pytest.raises(AppException) as err:
                case()
            assert not isinstance(err.value, CustomerKeyError)
            assert not any(c.value in str(err.value) for c in C)

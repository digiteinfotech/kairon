from typing import List, Text

from kairon.exceptions import AppException
from kairon.shared.kms import dependents, secret_values
from kairon.shared.kms.constants import KmsConfigState
from kairon.shared.kms.processor import CustomerKmsProcessor
from kairon.shared.utils import Utility


class SecretMigration:
    """Account-level view of, and move-back from, the customer-key scheme."""

    @staticmethod
    def status(account: int, user: Text) -> dict:
        """Admin only. Counts of legacy values still stored, per covered secret type; no values."""
        CustomerKmsProcessor.assert_account_admin(account, user)
        return {"legacy_values": dependents.count_legacy_by_type(account)}

    @staticmethod
    def precheck(account: int, user: Text) -> List[dependents.StoredValue]:
        """
        Admin only, draining configuration only. Decrypts every customer-key value before anything
        is rewritten; the first failure raises its category and nothing has changed.
        """
        CustomerKmsProcessor.assert_account_admin(account, user)
        config = CustomerKmsProcessor.get_config(account)
        if config is None or config.state != KmsConfigState.draining.value:
            raise AppException("Move-back is only available while the key configuration is draining")
        values = list(dependents.iter_customer_key_values(config))
        for stored in values:
            secret_values.unseal(config, stored.value)
        return values

    @staticmethod
    def move_back(account: int, user: Text) -> dict:
        """
        Rewrite every customer-key value as a legacy value, so a draining configuration can finish
        removal. Runs the pre-check first. Each value is replaced only if it is still the value that
        was checked, and is verified after the rewrite. A failure partway leaves every value readable
        under exactly one scheme; running again continues with what is left.
        """
        values = SecretMigration.precheck(account, user)
        config = CustomerKmsProcessor.get_config(account)
        moved = 0
        for stored in values:
            plaintext = secret_values.unseal(config, stored.value)
            legacy = Utility.encrypt_message(plaintext)
            if Utility.decrypt_message(legacy) != plaintext:
                raise AppException("Move-back verification failed; no further values were changed")
            result = stored.collection.update_one(
                {"_id": stored.doc_id, stored.field: stored.value}, {"$set": {stored.field: legacy}}
            )
            moved += result.modified_count
        removed = CustomerKmsProcessor.finish_removal_if_drained(account)
        remaining = 0 if removed else CustomerKmsProcessor.count_dependents(config)
        return {"moved": moved, "remaining": remaining, "removed": removed}

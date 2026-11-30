from typing import List, Text

from kairon.exceptions import AppException
from kairon.shared.kms import dependents, secret_values
from kairon.shared.kms.constants import KmsConfigState
from kairon.shared.kms.processor import CustomerKmsProcessor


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

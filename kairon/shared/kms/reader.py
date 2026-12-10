from typing import Optional, Text

from kairon.shared.kms import envelope
from kairon.shared.kms.constants import KmsEntryStatus
from kairon.shared.kms.data_objects import KmsManager


class LlmSecretReader:
    """Runtime read of a bot's LLM secret value from its KMS manager entry."""

    @staticmethod
    def read_item(bot: Optional[Text], llm_type: Text, field: Text) -> Optional[Text]:
        """
        The decrypted value of the bot's item for (llm_type, field), or None when the bot has no
        active entry or no such item. Only a database lookup happens in the None cases, never a KMS
        call. When the item exists and the KMS fails this raises CustomerKeyError: the caller must
        not fall back to the existing record. Nothing is cached; every call decrypts again.
        """
        if not bot:
            return None
        entry = KmsManager.objects(bot=bot, status=KmsEntryStatus.active.value).first()
        if entry is None:
            return None
        item = next((i for i in entry.secrets if i.llm_type == llm_type and i.field == field), None)
        if item is None:
            return None
        return envelope.decrypt_item(entry, item)

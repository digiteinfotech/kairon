from kairon.shared.account.data_objects import Account, Bot, BotAccess
from kairon.shared.data.audit.data_objects import AuditLogData
from kairon.shared.kms.data_objects import KmsManager

GCP_KEY = "projects/p1/locations/global/keyRings/ring1/cryptoKeys/key1"
GCP_KEY_2 = "projects/p1/locations/global/keyRings/ring1/cryptoKeys/key2"
AWS_KEY = "arn:aws:kms:us-east-1:123456789012:key/1234abcd-12ab-34cd-56ef-1234567890ab"
AWS_ROLE = "arn:aws:iam::123456789012:role/kairon-access"
IDENTITY = "kairon-access@customer-project.iam.gserviceaccount.com"
IDENTITY_2 = "second@customer-project.iam.gserviceaccount.com"


class World:
    """Accounts, bots and users for a test class. Roles are real BotAccess records."""

    def __init__(self, tag):
        self.tag = tag
        self.owner = f"{tag}_owner@example.com"
        self.designer = f"{tag}_designer@example.com"
        self.stranger = f"{tag}_stranger@example.com"
        self.accounts = []
        self.bots = []

    def make_bot(self, name="bot", account_user=None, admin=None, designer=None):
        account_user = account_user or self.owner
        account = Account.objects(user=account_user).first() or Account(name=f"{self.tag}-acc", user=account_user).save()
        if account.id not in self.accounts:
            self.accounts.append(account.id)
        bot = str(Bot(name=f"{self.tag}-{name}", account=account.id, user=account_user).save().id)
        self.bots.append(bot)
        BotAccess(accessor_email=admin or account_user, role="owner", bot=bot, bot_account=account.id,
                  user=account_user, status="active").save()
        BotAccess(accessor_email=designer or self.designer, role="designer", bot=bot, bot_account=account.id,
                  user=account_user, status="active").save()
        return bot, account.id

    def cleanup(self):
        KmsManager.objects(bot__in=self.bots).delete()
        for bot in self.bots:
            AuditLogData.objects(attributes__match={"key": "bot", "value": bot}).delete()
        BotAccess.objects(bot__in=self.bots).delete()
        Bot.objects(account__in=self.accounts).delete()
        Account.objects(id__in=self.accounts).delete()


def audit_entries(bot):
    return list(AuditLogData.objects(entity="KmsManager", attributes__match={"key": "bot", "value": bot}))

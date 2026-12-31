from datetime import datetime
from mongoengine import (
    StringField,
    DateTimeField, ValidationError, ListField, DictField,
    EmbeddedDocument, EmbeddedDocumentField
)
from kairon.shared.data.audit.data_objects import Auditlog
from kairon.shared.data.signals import push_notification, auditlogger
from kairon.shared.utils import Utility
from mongoengine import signals


@auditlogger.log
@push_notification.apply
class BotSecrets(Auditlog):
    secret_type = StringField(required=True)
    value = StringField(required=True)
    bot = StringField(required=True)
    user = StringField(required=True)
    timestamp = DateTimeField(default=datetime.utcnow)

    meta = {"indexes": [{"fields": ["bot", ("bot", "secret_type")]}]}

    @classmethod
    def pre_save_post_validation(cls, sender, document, **kwargs):
        if not Utility.check_empty_string(document.value):
            document.value = Utility.encrypt_message(document.value)


signals.pre_save_post_validation.connect(BotSecrets.pre_save_post_validation, sender=BotSecrets)

@auditlogger.log
@push_notification.apply
class LLMMetadata(Auditlog):
    provider = StringField(required=True, unique=True)
    schema = StringField(db_field="schema")
    type = StringField()
    description = StringField()
    properties = DictField(required=True)
    user = StringField(required=True)
    timestamp = DateTimeField(default=datetime.utcnow)

    meta = {
        "collection": "l_l_m_metadata",
        "indexes": [
            {"fields": ["provider"]}
        ]
    }

class LLMModels(EmbeddedDocument):
    completion = ListField(StringField(), default=list)
    reranking = ListField(StringField(), default=list)
    embedding = ListField(StringField(), default=list)

class EmbeddingInstructions(EmbeddedDocument):
    doc = StringField(default="")
    query = StringField(default="")

class EmbeddingConfig(EmbeddedDocument):
    model = StringField(default="")
    instructions = EmbeddedDocumentField(EmbeddingInstructions, default=EmbeddingInstructions)

@auditlogger.log
@push_notification.apply
class LLMSecret(Auditlog):
    embedding = EmbeddedDocumentField(EmbeddingConfig, default=EmbeddingConfig)
    llm_type = StringField(required=True)
    api_key = StringField(required=True)
    models = EmbeddedDocumentField(LLMModels, required=True)
    api_base_url = StringField()
    api_version = StringField()
    project = StringField()
    location = StringField()
    token = StringField()
    bot = StringField()
    user = StringField(required=True)
    timestamp = DateTimeField(default=datetime.utcnow)

    meta = {
        "indexes": [
            {"fields": ["llm_type"]}
        ]
    }

    def validate(self, clean=True):
        if clean:
            self.clean()

        required_fields = ['llm_type', 'api_key', 'models', 'user']
        for field in required_fields:
            if not getattr(self, field):
                raise ValidationError(f"{field} is required.")

        if not isinstance(self.models, LLMModels):
            raise ValidationError("Models must be an LLMModels object.")
        for field in ("completion", "reranking", "embedding"):
            values = getattr(self.models, field)
            if not isinstance(values, list) or not all(isinstance(model, str) for model in values):
                raise ValidationError(f"models.{field} should be a list of strings.")
        if not any((self.models.completion, self.models.reranking, self.models.embedding)):
            raise ValidationError("At least one model must be specified in completion, reranking, or embedding.")

        if not self.user or Utility.check_empty_string(self.user):
            raise ValidationError("User cannot be empty")

    def clean(self):
        self.llm_type = self.llm_type.strip().lower() if self.llm_type else None
        self.api_key = self.api_key.strip() if self.api_key else None
        self.api_base_url = self.api_base_url.strip() if self.api_base_url else None
        self.api_version = self.api_version.strip() if self.api_version else None
        self.project = self.project.strip() if self.project else None
        self.location = self.location.strip() if self.location else None
        self.token = self.token.strip() if self.token else None
        if isinstance(self.models, dict):
            self.models = LLMModels(**self.models)
        if isinstance(self.embedding, dict):
            emb = dict(self.embedding)
            if isinstance(emb.get("instructions"), dict):
                emb["instructions"] = EmbeddingInstructions(**emb["instructions"])
            self.embedding = EmbeddingConfig(**emb)
        if isinstance(self.embedding, EmbeddingConfig):
            self.embedding.model = self.embedding.model.strip() if self.embedding.model else ""
            if self.embedding.instructions:
                self.embedding.instructions.doc = self.embedding.instructions.doc.strip() if self.embedding.instructions.doc else ""
                self.embedding.instructions.query = self.embedding.instructions.query.strip() if self.embedding.instructions.query else ""
        if isinstance(self.models, LLMModels):
            for field in ("completion", "reranking", "embedding"):
                values = getattr(self.models, field) or []
                setattr(self.models, field, [m.strip() for m in values if isinstance(m, str) and m.strip()])


    @classmethod
    def pre_save_post_validation(cls, sender, document, **kwargs):
        if not Utility.check_empty_string(document.api_key):
            document.api_key = Utility.encrypt_message(document.api_key)
        if not Utility.check_empty_string(document.token):
            document.token = Utility.encrypt_message(document.token)


signals.pre_save_post_validation.connect(LLMSecret.pre_save_post_validation, sender=LLMSecret)
from enum import Enum

from kairon.shared.data.constant import ACCESS_ROLES

DEFAULT_INTENTS = {'restart', 'back', 'out_of_scope', 'session_start', 'nlu_fallback',"k_multimedia_msg"}

EXCLUDED_INTENTS = {'restart', 'back', 'out_of_scope', 'session_start'}

DEFAULT_ACTIONS = {'action_listen', 'action_restart', 'action_session_start', 'action_default_fallback',
                   'action_deactivate_loop', 'action_revert_fallback_events', 'action_default_ask_affirmation',
                   'action_default_ask_rephrase', 'action_two_stage_fallback', 'action_back', '...'}

SYSTEM_TRIGGERED_UTTERANCES = {'utter_default', 'utter_please_rephrase'}

OWNER_ACCESS = [ACCESS_ROLES.OWNER.value]

ADMIN_ACCESS = [ACCESS_ROLES.OWNER.value, ACCESS_ROLES.ADMIN.value]

DESIGNER_ACCESS = [ACCESS_ROLES.OWNER.value, ACCESS_ROLES.ADMIN.value, ACCESS_ROLES.DESIGNER.value]

TESTER_ACCESS = [ACCESS_ROLES.OWNER.value, ACCESS_ROLES.ADMIN.value, ACCESS_ROLES.DESIGNER.value, ACCESS_ROLES.TESTER.value]

CHAT_ACCESS = [ACCESS_ROLES.OWNER.value, ACCESS_ROLES.ADMIN.value, ACCESS_ROLES.DESIGNER.value, ACCESS_ROLES.TESTER.value, ACCESS_ROLES.CHAT.value]

VIEW_ACCESS = [ACCESS_ROLES.OWNER.value, ACCESS_ROLES.ADMIN.value, ACCESS_ROLES.DESIGNER.value, ACCESS_ROLES.TESTER.value, ACCESS_ROLES.CHAT.value, ACCESS_ROLES.VIEW.value]

AGENT_ACCESS = [ACCESS_ROLES.OWNER.value, ACCESS_ROLES.ADMIN.value, ACCESS_ROLES.DESIGNER.value, ACCESS_ROLES.TESTER.value, ACCESS_ROLES.CHAT.value, ACCESS_ROLES.VIEW.value, ACCESS_ROLES.AGENT.value]


KAIRON_USER_MSG_ENTITY = "kairon_user_msg"

FLATTENED_CONVERSATIONS = "flattened_conversations"


FAQ_DISABLED_ERR = "Faq feature is disabled for the bot! Please contact support."


class SLOT_SET_TYPE(str, Enum):
    FROM_VALUE = "from_value"
    RESET_SLOT = "reset_slot"


class FORM_SLOT_SET_TYPE(str, Enum):
    current = "current"
    custom = "custom"
    slot = "slot"


class SSO_TYPES(str, Enum):
    FACEBOOK = "facebook"
    LINKEDIN = "linkedin"
    GOOGLE = "google"


class UserActivityType(str, Enum):
    reset_password = "reset_password"
    reset_password_request = "reset_password_request"
    delete_user = "delete_user"
    delete_bot = "delete_bot"
    delete_account = "delete_account"
    transfer_ownership = "transfer_ownership"
    add_asset = "add_asset"
    delete_asset = "delete_asset"
    link_usage = "link_usage"
    login = 'login'
    user_consent = "user_consent"
    social_login = 'social_login'
    logout = 'logout'
    login_refresh_token = "login_refresh_token"
    invalid_login = 'invalid_login'
    download = "download"
    template_creation = 'template_creation'
    model_reload = "model_reload"


class EventClass(str, Enum):
    model_training = "model_training"
    model_testing = "model_testing"
    data_importer = "data_importer"
    delete_history = "delete_history"
    multilingual = "multilingual"
    data_generator = "data_generator"
    faq_importer = "faq_importer"
    pyscript_evaluator = "pyscript_evaluator"
    message_broadcast = "message_broadcast"
    web_search = "web_search"
    scheduler_evaluator = "scheduler_evaluator"
    content_importer = "content_importer"
    mail_channel_read_mails = "email_channel_read_mails"
    agentic_flow = "agentic_flow"
    catalog_integration = "catalog_integration"
    upload_file_handler = "upload_file_handler"
    analytics_pipeline = "analytics_pipeline"
    crm_lead_dispatch = "crm_lead_dispatch"
    crm_lead_analysis = "crm_lead_analysis"
    crm_lead_prompt_test = "crm_lead_prompt_test"

class CatalogSyncClass(str, Enum):
    petpooja = "petpooja"

class UploadHandlerClass(str, Enum):
    broadcast = "broadcast"
    crud_data = "crud_data"

class EventRequestType(str, Enum):
    trigger_async = "trigger_async"
    update_schedule = "update_schedule"
    add_schedule = "add_schedule"
    add_one_time_schedule = "add_one_time_schedule"
    resend_broadcast = "resend_broadcast"

class EventExecutor(str, Enum):
    aws_lambda = "aws_lambda"
    dramatiq = "dramatiq"
    standalone = "standalone"
    callback="callback"

class MaskingStrategy(str, Enum):
    from_right = "from_right"
    from_left = "from_left"


class PluginTypes(str, Enum):
    ip_info = "ip_info"
    gpt = "gpt"


class ChannelTypes(str, Enum):
    MSTEAMS = "msteams"
    WHATSAPP = "whatsapp"
    HANGOUTS = "hangouts"
    MESSENGER = "messenger"
    SLACK = "slack"
    TELEGRAM = "telegram"
    INSTAGRAM = "instagram"
    BUSINESS_MESSAGES = "business_messages"
    LINE = "line"
    MAIL = "mail"
    VOICE = "voice"

class CatalogProvider(str, Enum):
    PETPOOJA = "petpooja"

class ElementTypes(str, Enum):
    LINK = "link"
    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"
    BUTTON = "button"
    DROPDOWN = "dropdown"
    QUICK_REPLY = "quick_reply"
    FORMAT_TEXT = "formatText"
    MARKDOWN = "markdown"


class WhatsappBSPTypes(str, Enum):
    bsp_360dialog = "360dialog"
    bsp_gupshup = "gupshup"
    meta = "meta"


class VoiceProviderTypes(str, Enum):
    twilio = "twilio"
    exotel = "exotel"


class VoiceServiceType(str, Enum):
    stt = "stt"
    tts = "tts"


class STTProviderTypes(str, Enum):
    sarvam = "sarvam"
    aws_transcribe = "aws_transcribe"
    google = "google"
    deepgram = "deepgram"


class TTSProviderTypes(str, Enum):
    polly = "polly"
    sarvam = "sarvam"
    google = "google"
    elevenlabs = "elevenlabs"


class GPT3ResourceTypes(str, Enum):
    embeddings = "embeddings"
    chat_completion = "chat/completions"


class LLMResourceProvider(str, Enum):
    azure = "azure"
    openai = "openai"


class KaironSystemSlots(str, Enum):
    kairon_action_response = "kairon_action_response"
    bot = 'bot'
    image = "image"
    audio = "audio"
    video = "video"
    document = "document"
    doc_url = "doc_url"
    order = "order"
    payment = "payment"
    longitude = "longitude"
    latitude = "latitude"
    flow_reply = "flow_reply"
    quick_reply = "quick_reply"
    http_status_code = "http_status_code"
    mail_id = "mail_id"
    subject = "subject"
    body = "body"
    media_ids = 'media_ids'
    flow_dos='flow_docs'
    flow_images='flow_images'
    flow_data='flow_data'
    user_identifier = 'user_identifier'
    temp_token = 'temp_token'
    store_page_name = 'store_page_name'
    callback_identifier = 'callback_identifier'
    llm_call_id = "llm_call_id"
    redirect_url = "redirect_url"
    is_followup = "is_followup"
    parent_log_id = "parent_log_id"
    date = "date"
    cc = "cc"



class VectorEmbeddingsDatabases(str, Enum):
    qdrant = "qdrant"


class ActorType(str, Enum):
    pyscript_runner = "pyscript_runner"
    callable_runner = "callable_runner"
    analytics_runner = "analytics_runner"

class TriggerCondition(str, Enum):
    success = "success"
    failure = "failure"
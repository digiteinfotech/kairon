import io
from datetime import datetime

import pytest
from unittest.mock import patch, MagicMock, AsyncMock
from io import BytesIO

from PIL import Image

from kairon.exceptions import AppException
from kairon.shared.account.processor import AccountProcessor
from kairon.shared.chat.data_objects import Channels
from kairon.shared.chat.user_media import UserMedia
from kairon.shared.data.data_objects import UserMediaData, BotSettings
from kairon.shared.models import UserMediaUploadStatus, UserMediaUploadType
from mongoengine import connect


from kairon import Utility
import os


Utility.load_environment()
Utility.load_system_metadata()

@pytest.fixture
def sample_binary():
    return b"sample data"

@pytest.fixture(autouse=True, scope="function")
def setup():
    os.environ["system_file"] = "./tests/testing_data/system.yaml"
    Utility.load_environment()
    connect(**Utility.mongoengine_connection(Utility.environment["database"]["url"]))
    AccountProcessor.load_system_properties()




@pytest.mark.asyncio
async def test_db_user_media_data():
    os.environ["system_file"] = "./tests/testing_data/system.yaml"
    Utility.load_environment()
    Utility.load_system_metadata()
    connect(**Utility.mongoengine_connection(Utility.environment['database']["url"]))
    bot = "test-bot"
    media_id = "test-id"
    filename = "sample.mp3"
    sender_id = "user-123"

    UserMedia.create_user_media_data(bot, media_id, filename, sender_id)

    doc = UserMediaData.objects(media_id=media_id).get()
    assert doc.bot == bot
    assert doc.media_id == media_id
    assert doc.filename == filename
    assert doc.extension == ".mp3"
    assert doc.upload_status == UserMediaUploadStatus.processing.value
    assert doc.sender_id == sender_id
    assert isinstance(doc.timestamp, datetime)

    media_id = "upload-done-id"
    UserMedia.create_user_media_data("test-bot", media_id, "file.txt", "user-1")

    media_url = "https://cdn.test.com/file.txt"
    output_filename = "file.txt"
    filesize = 2048

    #done
    UserMedia.mark_user_media_data_upload_done(media_id, media_url, output_filename, filesize)

    doc = UserMediaData.objects(media_id=media_id).get()
    assert doc.upload_status == UserMediaUploadStatus.completed.value
    assert doc.media_url == media_url
    assert doc.output_filename == output_filename
    assert doc.filesize == filesize

    #fail
    media_id = "upload-fail-id"
    UserMedia.create_user_media_data("test-bot", media_id, "badfile.txt", "user-2")

    reason = "Invalid format"
    UserMedia.mark_user_media_data_upload_failed(media_id, reason)

    doc = UserMediaData.objects(media_id=media_id).get()
    assert doc.upload_status == UserMediaUploadStatus.failed.value
    assert doc.additional_info == {"message": reason}

    UserMediaData.objects().delete()

@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMedia.create_user_media_data")
@patch("kairon.shared.chat.user_media.UserMedia.save_media_content_task", new_callable=AsyncMock)
@patch("kairon.shared.chat.user_media.uuid7")
async def test_upload_media_contents(uuid_mock, save_task_mock, create_data_mock):
    file_mock = AsyncMock()
    file_mock.filename = "test.txt"
    file_mock.read = AsyncMock(return_value=b"test content")

    uuid_mock.return_value.hex = "fake-id"

    media_ids, _ = await UserMedia.upload_media_contents("bot1", "user@example.com", [file_mock])

    assert media_ids == ["fake-id"]
    create_data_mock.assert_called_once()
    save_task_mock.assert_called_once()

@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMedia.create_user_media_data")
@patch("kairon.shared.chat.user_media.UserMedia.save_media_content_task", new_callable=AsyncMock)
@patch("kairon.shared.chat.user_media.uuid7")
async def test_upload_multiple_media_contents(uuid_mock, save_task_mock, create_data_mock):
    file1 = AsyncMock()
    file1.filename = "file1.txt"
    file1.read = AsyncMock(return_value=b"content1")

    file2 = AsyncMock()
    file2.filename = "file2.txt"
    file2.read = AsyncMock(return_value=b"content2")

    uuid_mock.side_effect = [MagicMock(hex="id1"), MagicMock(hex="id2")]

    media_ids, _ = await UserMedia.upload_media_contents("bot123", "user@domain.com", [file1, file2])

    assert media_ids == ["id1", "id2"]
    assert create_data_mock.call_count == 2
    assert save_task_mock.call_count == 2



@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMediaData.objects")
@patch("kairon.shared.chat.user_media.CloudUtility.download_file_to_memory")
@patch("kairon.shared.chat.user_media.Utility")
async def test_get_media_content_buffer_base64(mock_utility, mock_download, mock_objects):
    fake_file = BytesIO(b"file content")
    fake_file.seek(0)

    mock_doc = MagicMock()
    mock_doc.output_filename = "file.txt"
    mock_doc.extension = ".txt"
    mock_doc.to_mongo.return_value.to_dict.return_value = {
        "media_id": "id",
        "bot": "test_bot",
        "sender_id": "I am sender"
    }
    mock_objects.get.return_value = mock_doc
    mock_download.return_value = fake_file
    mock_utility.environment = {"storage": {"user_media": {"bucket": "bucket"}}}

    content, filename, ext = await UserMedia.get_media_content_buffer("media123", base64_encode=True)

    assert isinstance(content, str)
    assert filename == "media_media123.txt"
    assert ext == ".txt"


@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMediaData.objects")
@patch("kairon.shared.chat.user_media.CloudUtility.download_file_to_memory")
@patch("kairon.shared.chat.user_media.Utility")
async def test_get_media_content_buffer_without_base64(mock_utility, mock_download, mock_objects):
    fake_file = BytesIO(b"plain content")
    fake_file.seek(0)

    mock_doc = MagicMock()
    mock_doc.output_filename = "plain.txt"
    mock_doc.extension = ".txt"
    mock_doc.to_mongo.return_value.to_dict.return_value = {
        "media_id": "plain-id",
        "bot": "bot_plain",
        "sender_id": "I am sender"
    }

    mock_objects.get.return_value = mock_doc
    mock_download.return_value = fake_file
    mock_utility.environment = {"storage": {"user_media": {"bucket": "bucket"}}}

    content, filename, ext = await UserMedia.get_media_content_buffer("plain-id", base64_encode=False)

    assert isinstance(content, BytesIO)
    assert content.getvalue() == b"plain content"
    assert filename == "media_plain-id.txt"
    assert ext == ".txt"


@patch("kairon.shared.chat.user_media.UserMediaData.objects")
def test_mark_user_media_data_upload_done(mock_objects):
    mock_doc = MagicMock()
    mock_objects.return_value.first.return_value = mock_doc

    UserMedia.mark_user_media_data_upload_done("media123", "url", "filename", 123)

    assert mock_doc.media_url == "url"
    assert mock_doc.output_filename == "filename"
    assert mock_doc.filesize == 123
    assert mock_doc.upload_status == UserMediaUploadStatus.completed.value
    mock_doc.save.assert_called_once()


@patch("kairon.shared.chat.user_media.UserMediaData.objects")
def test_mark_user_media_data_upload_failed(mock_objects):
    mock_doc = MagicMock()
    mock_objects.return_value.first.return_value = mock_doc

    UserMedia.mark_user_media_data_upload_failed("media123", "some error")

    assert mock_doc.upload_status == UserMediaUploadStatus.failed.value
    assert mock_doc.additional_info == {"message": "some error"}
    mock_doc.save.assert_called_once()


@patch("kairon.shared.chat.user_media.CloudUtility.upload_file_bytes")
@patch("kairon.shared.chat.user_media.Utility")
@patch("kairon.shared.chat.user_media.UserMedia.mark_user_media_data_upload_done")
def test_save_media_content_success(mock_mark_done, mock_utility, mock_upload):
    mock_utility.environment = {
        "storage": {
            "user_media": {
                "bucket": "bucket",
                "root_dir": "root",
                "allowed_extensions": [".txt"]
            }
        }
    }
    mock_upload.return_value = "uploaded_url"

    UserMedia.save_media_content("bot", "user", "mediaid", b"abc", "file.txt")

    mock_mark_done.assert_called_once()


@patch("kairon.shared.chat.user_media.CloudUtility.upload_file_bytes", side_effect=Exception("upload failed"))
@patch("kairon.shared.chat.user_media.Utility")
@patch("kairon.shared.chat.user_media.UserMedia.mark_user_media_data_upload_failed")
def test_save_media_content_failure(mock_mark_failed, mock_utility, mock_upload):
    mock_utility.environment = {
        "storage": {
            "user_media": {
                "bucket": "bucket",
                "root_dir": "root",
                "allowed_extensions": [".txt"]
            }
        }
    }

    with pytest.raises(AppException, match="File upload for mediaid failed"):
        UserMedia.save_media_content("bot", "user", "mediaid", b"abc", "file.txt")

    mock_mark_failed.assert_called_once()


def test_save_media_content_invalid_extension():
    from kairon.shared.chat import user_media
    user_media.Utility.environment = {
        "storage": {
            "user_media": {
                "allowed_extensions": [".txt"]
            }
        }
    }

    with pytest.raises(AppException, match="Only"):
        UserMedia.save_media_content("bot", "user", "mediaid", b"abc", "file.exe")


def test_save_media_content_no_filename():
    with pytest.raises(AppException, match="filename must be provided"):
        UserMedia.save_media_content("bot", "user", "mediaid", b"abc", None)

def test_save_media_content_with_root_dir_and_output_filename():
    bot = "test_bot"
    sender_id = "user@example.com"
    media_id = "12345"
    binary_data = b"dummy content"
    filename = "file.txt"
    root_dir = "/custom/root_dir"
    output_filename = "/custom/root_dir/custom_output.txt"

    with patch("kairon.shared.chat.user_media.CloudUtility.upload_file_bytes") as mock_upload, \
            patch("kairon.shared.chat.user_media.UserMedia.mark_user_media_data_upload_done") as mock_mark_done, \
            patch.dict("kairon.shared.utils.Utility.environment",
                       {"storage": {"user_media": {"bucket": "dummy-bucket",
                                                   "allowed_extensions": [".txt", ".pdf"],
                                                   "root_dir": "/default/root"}}}):
        mock_upload.return_value = "https://dummy-bucket.s3.amazonaws.com/custom_output.txt"
        UserMedia.save_media_content(
            bot=bot,
            sender_id=sender_id,
            media_id=media_id,
            binary_data=binary_data,
            filename=filename,
            root_dir=root_dir,
            output_filename=output_filename
        )
        mock_upload.assert_called_once_with(binary_data, "dummy-bucket", output_filename)
        mock_mark_done.assert_called_once()
        args, kwargs = mock_mark_done.call_args
        assert kwargs["media_id"] == media_id
        assert kwargs["media_url"] == "https://dummy-bucket.s3.amazonaws.com/custom_output.txt"
        assert kwargs["output_filename"] == output_filename
        assert kwargs["filesize"] == len(binary_data)


@patch("kairon.shared.chat.user_media.CloudUtility.upload_file_bytes")
@patch("kairon.shared.chat.user_media.UserMedia.mark_user_media_data_upload_done")
def test_save_media_content_jpg_to_jpeg_conversion(mock_mark_done, mock_upload):
    """Ensure .jpg images are converted to .jpeg before upload."""
    img = Image.new("RGB", (10, 10), color="red")
    jpg_buffer = io.BytesIO()
    img.save(jpg_buffer, format="JPEG")
    jpg_bytes = jpg_buffer.getvalue()

    from kairon.shared.chat import user_media
    user_media.Utility.environment = {
        "storage": {
            "user_media": {
                "bucket": "bucket",
                "root_dir": "root",
                "allowed_extensions": [".jpeg", ".jpg", ".png"]
            }
        }
    }

    mock_upload.return_value = "uploaded_url"

    UserMedia.save_media_content("bot", "user", "mediaid", jpg_bytes, "image.jpg")

    mock_upload.assert_called_once()
    args, kwargs = mock_upload.call_args
    uploaded_bytes = args[0]

    uploaded_img = Image.open(io.BytesIO(uploaded_bytes))
    assert uploaded_img.format == "JPEG"

    uploaded_path = args[2]
    assert uploaded_path.endswith(".jpeg")

    mock_mark_done.assert_called_once()


@patch("kairon.shared.chat.user_media.CloudUtility.upload_file_bytes")
@patch("kairon.shared.chat.user_media.UserMedia.mark_user_media_data_upload_done")
def test_save_media_content_non_jpg_no_conversion(mock_mark_done, mock_upload):
    """Ensure non-JPG images or files are not converted."""
    binary_data = b"test-binary-data"

    from kairon.shared.chat import user_media
    user_media.Utility.environment = {
        "storage": {
            "user_media": {
                "bucket": "bucket",
                "root_dir": "root",
                "allowed_extensions": [".txt", ".jpeg", ".jpg"]
            }
        }
    }

    mock_upload.return_value = "uploaded_url"

    UserMedia.save_media_content("bot", "user", "mediaid", binary_data, "file.txt")

    mock_upload.assert_called_once()
    args, kwargs = mock_upload.call_args

    assert args[0] == binary_data
    assert args[2].endswith(".txt")

    mock_mark_done.assert_called_once()


@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMedia.extract_media_information")
@patch("kairon.shared.chat.user_media.UserMedia.save_media_content", autospec=True)
async def test_save_media_content_task(mock_save, mock_extract_media_information):
    await UserMedia.save_media_content_task("bot", "user", "id", b"data", "file.txt")
    mock_save.assert_called_once()
    mock_extract_media_information.assert_called_once()


@patch("kairon.shared.chat.user_media.MarkdownPdf")
@patch("kairon.shared.chat.user_media.fitz")
@patch("kairon.shared.chat.user_media.UserMedia.save_media_content")
@patch("kairon.shared.chat.user_media.UserMedia.create_user_media_data")
@patch("kairon.shared.chat.user_media.uuid7")
def test_save_markdown_as_pdf(mock_uuid, mock_create, mock_save, mock_fitz, mock_md_pdf):
    mock_uuid.return_value.hex = "mediaid"
    mock_writer = MagicMock()
    mock_writer.close = MagicMock()
    mock_writer.out_file = BytesIO()

    mock_pdf = MagicMock()
    mock_pdf.writer = mock_writer
    mock_pdf.out_file = BytesIO(b"%PDF-1.4 fake pdf")
    mock_pdf.hrefs = []
    mock_pdf.meta = {}
    mock_md_pdf.return_value = mock_pdf

    doc_mock = MagicMock()
    doc_mock.write.return_value = b"binary"
    mock_fitz.Story.add_pdf_links.return_value = doc_mock

    result, media_id = UserMedia.save_markdown_as_pdf("bot", "user", "# Hello", "file.pdf")

    assert result == b"binary"
    assert media_id == "mediaid"
    mock_create.assert_called_once()
    mock_save.assert_called_once()


def test_save_markdown_as_pdf_invalid_path():
    with pytest.raises(AppException, match="must have a .pdf extension"):
        UserMedia.save_markdown_as_pdf("bot", "user", "# Hello", "file.doc")

@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMediaData.objects")
async def test_get_media_content_buffer_not_found(mock_objects):
    mock_objects.get.side_effect = Exception("Not Found")

    with pytest.raises(Exception, match="Not Found"):
        await UserMedia.get_media_content_buffer("non-existent-id", base64_encode=True)


@pytest.mark.asyncio
async def test_upload_empty_media_list():
    media_ids, _ = await UserMedia.upload_media_contents("bot123", "user@domain.com", [])
    assert media_ids == []

@patch("kairon.shared.chat.user_media.UserMediaData.objects")
def test_mark_user_media_data_upload_done_not_found(mock_objects):
    mock_objects.return_value.get.return_value = None
    UserMedia.mark_user_media_data_upload_done("notfound", "url", "file", 0)


@patch("kairon.shared.chat.user_media.UserMediaData.objects")
def test_mark_user_media_data_upload_failed_not_found(mock_objects):
    mock_objects.return_value.get.return_value = None
    UserMedia.mark_user_media_data_upload_failed("notfound", "fail reason")


@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMedia.create_user_media_data")
@patch("kairon.shared.chat.user_media.uuid7")
@patch("kairon.shared.chat.user_media.requests.get")
@patch("kairon.chat.handlers.channels.clients.whatsapp.factory.WhatsappFactory.get_client")
async def test_save_whatsapp_media_content_360dialog_success(mock_get_client, mock_requests_get, mock_uuid, mock_create):
    bot = "bot1"
    sender_id = "user1"
    whatsapp_media_id = "media123"
    config = {"bsp_type": "360dialog", "api_key": "key123"}

    mock_client_instance = MagicMock()
    mock_client_instance.get_media_info.return_value = (
        "https://waba-v2.360dialog.io/path/file.jpg",
        {"D360-API-KEY": "key123"},
        "whatsapp_360_media123.jpg",
    )
    mock_get_client.return_value = MagicMock(return_value=mock_client_instance)

    mock_download_resp = MagicMock()
    mock_download_resp.status_code = 200
    mock_download_resp.iter_content = MagicMock(return_value=[b"chunk1", b"chunk2"])
    mock_requests_get.return_value = mock_download_resp

    mock_uuid.return_value.hex = "uuid123"

    created = []
    with patch("asyncio.create_task", lambda coro: created.append(coro)):
        result = UserMedia.save_whatsapp_media_content(bot, sender_id, whatsapp_media_id, config)

    assert result == ["uuid123"]
    mock_client_instance.get_media_info.assert_called_once_with(whatsapp_media_id, config, media_data=None)
    mock_create.assert_called_once_with(
        bot=bot,
        media_id="uuid123",
        filename="whatsapp_360_media123.jpg",
        sender_id=sender_id,
        upload_type=UserMediaUploadType.user_uploaded.value,
        user_id=None
    )
    assert len(created) == 1

@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMedia.create_user_media_data")
@patch("kairon.shared.chat.user_media.uuid7")
@patch("kairon.shared.chat.user_media.requests.get")
@patch("kairon.chat.handlers.channels.clients.whatsapp.factory.WhatsappFactory.get_client")
async def test_save_whatsapp_media_content_meta_success(mock_get_client, mock_requests_get, mock_uuid, mock_create):
    bot = "bot2"
    sender_id = "user2"
    whatsapp_media_id = "media456"
    config = {"bsp_type": "meta", "access_token": "token456"}

    mock_client_instance = MagicMock()
    mock_client_instance.get_media_info.return_value = (
        "https://graph.facebook.com/path/file.mp4",
        {"Authorization": "Bearer token456"},
        "whatsapp_meta_media456.mp4",
    )
    mock_get_client.return_value = MagicMock(return_value=mock_client_instance)

    mock_download_resp = MagicMock()
    mock_download_resp.status_code = 200
    mock_download_resp.iter_content = MagicMock(return_value=[b"data1", b"data2"])
    mock_requests_get.return_value = mock_download_resp

    mock_uuid.return_value.hex = "uuid456"

    called = []
    with patch("asyncio.create_task", lambda coro: called.append(coro)):
        result = UserMedia.save_whatsapp_media_content(bot, sender_id, whatsapp_media_id, config)

    assert result == ["uuid456"]
    mock_client_instance.get_media_info.assert_called_once_with(whatsapp_media_id, config, media_data=None)
    mock_create.assert_called_once()


def created_coros(coros):
    return coros


@pytest.mark.asyncio
@patch("kairon.chat.handlers.channels.clients.whatsapp.factory.WhatsappFactory.get_client")
def test_save_whatsapp_media_content_360dialog_failure(mock_get_client):
    config = {"bsp_type": "360dialog", "api_key": "key"}
    mock_client_instance = MagicMock()
    mock_client_instance.get_media_info.side_effect = AppException("Failed to download media from 360 dialog: 500")
    mock_get_client.return_value = MagicMock(return_value=mock_client_instance)

    with pytest.raises(AppException) as exc:
        UserMedia.save_whatsapp_media_content("b", "s", "id", config)
    assert "Failed to download media from 360 dialog" in str(exc.value)


@pytest.mark.asyncio
@patch("kairon.chat.handlers.channels.clients.whatsapp.factory.WhatsappFactory.get_client")
def test_save_whatsapp_media_content_meta_failure(mock_get_client):
    config = {"bsp_type": "meta", "access_token": "token"}
    mock_client_instance = MagicMock()
    mock_client_instance.get_media_info.side_effect = AppException("Failed to get url from meta for media: id")
    mock_get_client.return_value = MagicMock(return_value=mock_client_instance)

    with pytest.raises(AppException) as exc:
        UserMedia.save_whatsapp_media_content("b", "s", "id", config)
    assert "Failed to get url from meta" in str(exc.value)


@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.requests.get")
@patch("kairon.shared.chat.user_media.UserMedia.create_user_media_data")
@patch("kairon.shared.chat.user_media.uuid7")
@patch("kairon.chat.handlers.channels.clients.whatsapp.factory.WhatsappFactory.get_client")
async def test_save_whatsapp_media_content_gupshup_success(mock_get_client, mock_uuid, mock_create, mock_requests_get):
    bot = "bot_gs"
    sender_id = "user_gs"
    whatsapp_media_id = "gs_media_001"
    config = {
        "bsp_type": "gupshup",
        "partner_app_token": "gs_token_abc",
        "app_id": "gs_app_123"
    }

    mock_client_instance = MagicMock()
    mock_client_instance.get_media_info.return_value = (
        "https://media.gupshup.com/gs_media_001.pdf",
        {"Authorization": "gs_token_abc"},
        "whatsapp_gupshup_gs_media_001.pdf",
    )
    mock_get_client.return_value = MagicMock(return_value=mock_client_instance)

    mock_download_resp = MagicMock()
    mock_download_resp.status_code = 200
    mock_download_resp.iter_content = MagicMock(return_value=[b"pdfdata1", b"pdfdata2"])
    mock_requests_get.return_value = mock_download_resp

    mock_uuid.return_value.hex = "uuid_gs_001"

    called = []
    with patch("asyncio.create_task", lambda coro: called.append(coro)):
        result = UserMedia.save_whatsapp_media_content(bot, sender_id, whatsapp_media_id, config)

    assert result == ["uuid_gs_001"]
    mock_client_instance.get_media_info.assert_called_once_with(whatsapp_media_id, config, media_data=None)
    mock_create.assert_called_once_with(
        bot=bot,
        media_id="uuid_gs_001",
        filename="whatsapp_gupshup_gs_media_001.pdf",
        sender_id=sender_id,
        upload_type=UserMediaUploadType.user_uploaded.value,
        user_id=None
    )
    assert len(called) == 1


@patch("kairon.chat.handlers.channels.clients.whatsapp.factory.WhatsappFactory.get_client")
def test_save_whatsapp_media_content_gupshup_download_failure(mock_get_client):
    config = {
        "bsp_type": "gupshup",
        "partner_app_token": "gs_token_abc",
        "app_id": "gs_app_123"
    }

    mock_client_instance = MagicMock()
    mock_client_instance.get_media_info.side_effect = AppException("Failed to get media info from Gupshup: 403")
    mock_get_client.return_value = MagicMock(return_value=mock_client_instance)

    with pytest.raises(AppException) as exc:
        UserMedia.save_whatsapp_media_content("b", "s", "bad_id", config)
    assert "Failed to get media info from Gupshup" in str(exc.value)



@patch("kairon.shared.chat.user_media.Actions")
@patch("kairon.shared.chat.user_media.PromptAction")
@patch("kairon.shared.chat.user_media.Rules")
@patch("kairon.shared.chat.user_media.logger")
@patch("kairon.shared.utils.Utility.environment", {
    "notifications": {"enable": False},
    "events": {
        "audit_logs": {
            "attributes": []
        }
    }
})
def test_add_media_extraction_flow_if_not_exist(mock_logger, mock_rules, mock_prompt_action, mock_actions):
    bot = "test_bot"

    mock_actions.objects.return_value.first.return_value = None
    mock_prompt_action.objects.return_value.first.return_value = None
    mock_rules.objects.return_value.first.return_value = None

    mock_action_instance = MagicMock()
    mock_actions.return_value = mock_action_instance

    mock_prompt_action_instance = MagicMock()
    mock_prompt_action.return_value = mock_prompt_action_instance

    mock_rule_instance = MagicMock()
    mock_rules.return_value = mock_rule_instance

    UserMedia.add_media_extraction_flow_if_not_exist(bot)

    mock_actions.objects.assert_called_once_with(bot=bot, name=f"{UserMedia.MEDIA_EXTRACTION_FLOW_NAME}_prompt_action")
    mock_prompt_action.objects.assert_called_once_with(bot=bot, name=f"{UserMedia.MEDIA_EXTRACTION_FLOW_NAME}_prompt_action")
    mock_rules.objects.assert_called_once_with(block_name=UserMedia.MEDIA_EXTRACTION_FLOW_NAME, bot=bot)

    mock_action_instance.save.assert_called_once()
    mock_prompt_action_instance.save.assert_called_once()
    mock_rule_instance.save.assert_called_once()

    mock_logger.exception.assert_not_called()

@patch("kairon.shared.chat.user_media.logger")
def test_add_media_extraction_flow_if_not_exist_exception(mock_logger):
    bot = "test_bot"

    with patch("kairon.shared.chat.user_media.Actions.objects", side_effect=Exception("Database error")):
        with pytest.raises(AppException, match="Failed to add media extraction flow: Database error"):
            UserMedia.add_media_extraction_flow_if_not_exist(bot)

    mock_logger.exception.assert_called_once()




@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMedia.add_media_extraction_flow_if_not_exist")
@patch("kairon.shared.chat.user_media.AgenticFlow")
async def test_extract_media_information_execution_error(mock_agentic_flow, mock_add_flow):
    bot = "test_bot"
    media_id = "media123"
    sender_id = "user123"

    mock_flow_instance = MagicMock()
    mock_flow_instance.execute_rule = AsyncMock(return_value=(None, "Execution error"))
    mock_agentic_flow.return_value = mock_flow_instance

    with pytest.raises(AppException, match="Failed to extract media information: Execution error"):
        await UserMedia.extract_media_information(bot, media_id, sender_id)

    mock_add_flow.assert_called_once_with(bot)
    mock_agentic_flow.assert_called_once_with(bot, slot_vals={"media_ids": [media_id]}, sender_id=sender_id)
    mock_flow_instance.execute_rule.assert_called_once_with(UserMedia.MEDIA_EXTRACTION_FLOW_NAME)


@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMedia.add_media_extraction_flow_if_not_exist")
@patch("kairon.shared.chat.user_media.AgenticFlow")
@patch("kairon.shared.chat.user_media.UserMediaData.objects")
async def test_extract_media_information_success(mock_objects, mock_agentic_flow, mock_add_flow):
    bot = "test_bot"
    media_id = "media123"
    sender_id = "user123"

    mock_flow_instance = MagicMock()
    mock_flow_instance.execute_rule = AsyncMock(return_value=([{"text": "Extracted summary"}], None))
    mock_agentic_flow.return_value = mock_flow_instance

    mock_media_data = MagicMock()
    mock_media_data.summary = "Extracted summary"
    mock_objects.get.return_value = mock_media_data

    await UserMedia.extract_media_information(bot, media_id, sender_id)

    mock_add_flow.assert_called_once_with(bot)
    mock_agentic_flow.assert_called_once_with(bot, slot_vals={"media_ids": [media_id]}, sender_id=sender_id)
    mock_flow_instance.execute_rule.assert_called_once_with(UserMedia.MEDIA_EXTRACTION_FLOW_NAME)
    assert mock_media_data.summary == "Extracted summary"

@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMedia.add_media_extraction_flow_if_not_exist")
@patch("kairon.shared.chat.user_media.AgenticFlow")
@patch("kairon.shared.chat.user_media.UserMediaData.objects")
async def test_extract_media_information_exceptions(mock_objects, mock_agentic_flow, mock_add_flow):
    bot = "test_bot"
    media_id = "media123"
    sender_id = "user123"

    mock_flow_instance = MagicMock()
    mock_flow_instance.execute_rule = AsyncMock(return_value=(None, "Some error occurred"))
    mock_agentic_flow.return_value = mock_flow_instance

    with pytest.raises(AppException, match="Failed to extract media information: Some error occurred"):
        await UserMedia.extract_media_information(bot, media_id, sender_id)

    mock_flow_instance.execute_rule = AsyncMock(return_value=([], None))
    mock_agentic_flow.return_value = mock_flow_instance

    with pytest.raises(AppException, match=f"extraction prompt action execution failed: {media_id}"):
        await UserMedia.extract_media_information(bot, media_id, sender_id)



@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.asyncio.create_task")
@patch("kairon.shared.chat.user_media.requests.get")
@patch("kairon.shared.chat.user_media.UserMedia.create_user_media_data")
@patch("kairon.chat.handlers.channels.clients.whatsapp.factory.WhatsappFactory.get_client")
def test_save_whatsapp_media_content_background_task_failure(mock_get_client, mock_create_user_media_data, mock_requests_get, mock_create_task):
    bot = "test_bot"
    sender_id = "user123"
    whatsapp_media_id = "media123"
    config = {"bsp_type": "meta", "access_token": "test_token"}

    mock_client_instance = MagicMock()
    mock_client_instance.get_media_info.return_value = (
        "http://example.com/media",
        {"Authorization": "Bearer test_token"},
        "whatsapp_meta_media123.png",
    )
    mock_get_client.return_value = MagicMock(return_value=mock_client_instance)

    mock_media_resp = MagicMock()
    mock_media_resp.status_code = 200
    mock_media_resp.iter_content.return_value = [b"chunk1", b"chunk2"]
    mock_requests_get.return_value = mock_media_resp

    def mock_background_task(*args, **kwargs):
        raise Exception("Background task failed")
    mock_create_task.side_effect = mock_background_task

    with pytest.raises(Exception, match="Background task failed"):
        UserMedia.save_whatsapp_media_content(bot, sender_id, whatsapp_media_id, config)

    mock_requests_get.assert_called()
    mock_create_user_media_data.assert_called_once()
    mock_create_task.assert_called_once()




@patch("kairon.shared.chat.user_media.asyncio.create_task")
@patch("kairon.shared.chat.user_media.requests.get")
@patch("kairon.shared.chat.user_media.UserMedia.create_user_media_data")
@patch("kairon.chat.handlers.channels.clients.whatsapp.factory.WhatsappFactory.get_client")
def test_save_whatsapp_media_content_success(mock_get_client, mock_create_user_media_data, mock_requests_get, mock_create_task):
    bot = "test_bot"
    sender_id = "user123"
    whatsapp_media_id = "media123"
    config = {"bsp_type": "meta", "access_token": "test_token"}

    mock_client_instance = MagicMock()
    mock_client_instance.get_media_info.return_value = (
        "http://example.com/media",
        {"Authorization": "Bearer test_token"},
        "whatsapp_meta_media123.png",
    )
    mock_get_client.return_value = MagicMock(return_value=mock_client_instance)

    mock_media_resp = MagicMock()
    mock_media_resp.status_code = 200
    mock_media_resp.iter_content.return_value = [b"chunk1", b"chunk2"]
    mock_requests_get.return_value = mock_media_resp

    mock_create_task.return_value = None

    result = UserMedia.save_whatsapp_media_content(bot, sender_id, whatsapp_media_id, config)

    assert result == [mock_create_user_media_data.call_args[1]["media_id"]]
    mock_requests_get.assert_called()
    mock_create_user_media_data.assert_called_once()
    mock_create_task.assert_called_once()


@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMedia.save_media_content_task", new_callable=AsyncMock)
@patch("kairon.shared.chat.user_media.UserMedia.create_user_media_data")
async def test_upload_media_content_sync(mock_create_user_media_data, mock_save_media_content_task):
    bot = "test_bot"
    sender_id = "user123"
    files = [MagicMock(), MagicMock()]

    files[0].filename = "file1.txt"
    files[1].filename = "file2.txt"
    files[0].read = AsyncMock(return_value=b"binary_data_1")
    files[1].read = AsyncMock(return_value=b"binary_data_2")

    media_ids, file_names = await UserMedia.upload_media_content_sync(bot, sender_id, files)

    assert len(media_ids) == 2
    assert len(file_names) == 2
    assert file_names == ["file1.txt", "file2.txt"]
    assert mock_create_user_media_data.call_count == 2
    assert mock_save_media_content_task.call_count == 2

    mock_create_user_media_data.assert_any_call(
        bot=bot,
        media_id=media_ids[0],
        filename="file1.txt",
        sender_id=sender_id
    )
    mock_create_user_media_data.assert_any_call(
        bot=bot,
        media_id=media_ids[1],
        filename="file2.txt",
        sender_id=sender_id
    )

    mock_save_media_content_task.assert_any_await(
        bot=bot,
        sender_id=sender_id,
        media_id=media_ids[0],
        binary_data=b"binary_data_1",
        filename="file1.txt",
        execute_summarizarion=False
    )
    mock_save_media_content_task.assert_any_await(
        bot=bot,
        sender_id=sender_id,
        media_id=media_ids[1],
        binary_data=b"binary_data_2",
        filename="file2.txt",
        execute_summarizarion=False
    )


@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMedia.save_media_content")
@patch("kairon.shared.chat.user_media.UserMedia.create_user_media_data")
@patch("kairon.shared.chat.user_media.uuid7")
@patch("kairon.shared.chat.user_media.requests.get")
async def test_save_whatsapp_media_and_get_url_360dialog_success(
    mock_get,
    mock_uuid,
    mock_create,
    mock_save_media
):
    bot = "bot1"
    sender_id = "user1"
    whatsapp_media_id = "media123"
    config = {
        "bsp_type": "360dialog",
        "api_key": "key123"
    }
    description = "Issue description"

    resp_info = MagicMock()
    resp_info.status_code = 200
    resp_info.json.return_value = {
        "url": "https://lookaside.fbsbx.com/path/file.jpg",
        "mime_type": "image/jpeg"
    }

    resp_media = MagicMock()
    resp_media.status_code = 200
    resp_media.iter_content.return_value = [b"chunk1", b"chunk2"]

    mock_get.side_effect = [resp_info, resp_media]

    mock_uuid.return_value.hex = "uuid123"

    mock_save_media.return_value = "https://s3.aws/test/file.jpg"

    created = []
    with patch("asyncio.create_task", lambda coro: created.append(coro)):
        result = UserMedia.save_whatsapp_media_and_get_url(
            bot,
            sender_id,
            whatsapp_media_id,
            config,
            description
        )

    assert result == ["uuid123"]

    assert mock_get.call_count == 2

    mock_create.assert_called_once_with(
        bot=bot,
        media_id="uuid123",
        filename="whatsapp_360_media123.jpg",
        sender_id=sender_id,
        upload_type=UserMediaUploadType.user_uploaded.value,
        additional_info={"phone_number": "user1", "description": description},
        user_id=None
    )


@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMedia.save_media_content")
@patch("kairon.shared.chat.user_media.UserMedia.create_user_media_data")
@patch("kairon.shared.chat.user_media.uuid7")
@patch("kairon.shared.chat.user_media.requests.get")
async def test_save_whatsapp_media_and_get_url_meta_image_success(
    mock_get,
    mock_uuid,
    mock_create,
    mock_save_media
):
    bot = "bot2"
    sender_id = "user2"
    whatsapp_media_id = "media456"
    config = {
        "bsp_type": "meta",
        "access_token": "token456",
        "from_phone_number_id": "test_from_phone_number_id"
    }
    description = "Test image upload"

    media_info_resp = MagicMock()
    media_info_resp.status_code = 200
    media_info_resp.json.return_value = {
        "url": "https://graph.facebook.com/path/file.jpg",
        "mime_type": "image/jpeg"
    }

    media_download_resp = MagicMock()
    media_download_resp.status_code = 200
    media_download_resp.iter_content.return_value = [
        b"imgdata1",
        b"imgdata2"
    ]

    mock_get.side_effect = [
        media_info_resp,
        media_download_resp
    ]

    mock_uuid.return_value.hex = "uuid456"

    mock_save_media.return_value = "https://s3.aws/test/image.jpg"

    created = []
    with patch("asyncio.create_task", lambda coro: created.append(coro)):
        result = UserMedia.save_whatsapp_media_and_get_url(
            bot,
            sender_id,
            whatsapp_media_id,
            config,
            description
        )

    assert result == ["uuid456"]

    assert mock_get.call_count == 2

    mock_get.assert_any_call(
        f"https://graph.facebook.com/v19.0/{whatsapp_media_id}",
        params={
            "fields": "url",
            "access_token": config["access_token"]
        },
        timeout=10
    )

    mock_create.assert_called_once_with(
        bot=bot,
        media_id="uuid456",
        filename="whatsapp_meta_media456.jpg",
        sender_id=sender_id,
        upload_type=UserMediaUploadType.user_uploaded.value,
        additional_info={"phone_number": "user2", "description": description},
        user_id=None
    )


@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.requests.get")
def test_save_whatsapp_media_and_get_url_360dialog_failure(mock_get):

    config = {
        "bsp_type": "360dialog",
        "api_key": "key"
    }

    resp = MagicMock()
    resp.status_code = 500
    resp.text = "error"

    mock_get.return_value = resp

    with pytest.raises(AppException) as exc:
        UserMedia.save_whatsapp_media_and_get_url(
            "bot",
            "sender",
            "media_id",
            config,
            "desc"
        )

    assert "Failed to download media from 360 dialog" in str(exc.value)

@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.requests.get")
def test_save_whatsapp_media_and_get_url_download_failure(mock_get):

    config = {
        "bsp_type": "meta",
        "access_token": "token",
        "from_phone_number_id": "test_from_phone_number_id"
    }

    info_resp = MagicMock()
    info_resp.status_code = 200
    info_resp.json.return_value = {
        "url": "https://test.com/file.jpg",
        "mime_type": "image/jpeg"
    }

    download_resp = MagicMock()
    download_resp.status_code = 404

    mock_get.side_effect = [
        info_resp,
        download_resp
    ]

    with pytest.raises(AppException) as exc:
        UserMedia.save_whatsapp_media_and_get_url(
            "bot",
            "sender",
            "media_id",
            config,
            "desc"
        )

    assert "Failed to download media" in str(exc.value)


@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.requests.get")
@patch("kairon.shared.chat.user_media.UserMedia.save_media_content")
@patch("kairon.shared.chat.user_media.UserMedia.create_user_media_data")
@patch("kairon.shared.chat.user_media.uuid7")
@patch("kairon.chat.handlers.channels.clients.whatsapp.factory.WhatsappFactory.get_client")
async def test_save_whatsapp_media_and_get_url_gupshup_success(
    mock_get_client,
    mock_uuid,
    mock_create,
    mock_save_media,
    mock_requests_get
):
    bot = "bot_gs"
    sender_id = "user_gs"
    whatsapp_media_id = "gs_media_doc_001"
    config = {
        "bsp_type": "gupshup",
        "partner_app_token": "gs_partner_token",
        "app_id": "gs_app_456"
    }
    description = "Patient document"

    mock_client_instance = MagicMock()
    mock_client_instance.get_media_info.return_value = (
        "https://media.gupshup.com/gs_media_doc_001.pdf",
        {"Authorization": "gs_partner_token"},
        "whatsapp_gupshup_gs_media_doc_001.pdf",
    )
    mock_get_client.return_value = MagicMock(return_value=mock_client_instance)

    mock_download_resp = MagicMock()
    mock_download_resp.status_code = 200
    mock_download_resp.iter_content = MagicMock(return_value=[b"docchunk1", b"docchunk2"])
    mock_requests_get.return_value = mock_download_resp

    mock_uuid.return_value.hex = "uuid_gs_doc_001"
    mock_save_media.return_value = "https://s3.aws/test/doc.pdf"

    called = []
    with patch("asyncio.create_task", lambda coro: called.append(coro)):
        result = UserMedia.save_whatsapp_media_and_get_url(
            bot, sender_id, whatsapp_media_id, config, description
        )

    assert result == ["uuid_gs_doc_001"]
    # Verify partner_app_token — not api_key — is used to construct the client
    mock_get_client.assert_called_once_with("gupshup")
    mock_client_instance.get_media_info.assert_called_once_with(whatsapp_media_id, config)
    mock_create.assert_called_once_with(
        bot=bot,
        media_id="uuid_gs_doc_001",
        filename="whatsapp_gupshup_gs_media_doc_001.pdf",
        sender_id=sender_id,
        upload_type=UserMediaUploadType.user_uploaded.value,
        additional_info={"phone_number": sender_id, "description": description},
        user_id=None
    )


@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMedia.get_media_content_buffer")
async def test_get_media_content(mock_get_buffer):
    media_id = "0196c9efbf547b81a66ba2af7b72d5ba"
    bot = "682323a603ec3be7dcaa75bc"

    UserMediaData(
        media_id="0196c9efbf547b81a66ba2af7b72d5ba",
        filename="whataspp_360_885215267637065.jpg",
        extension=".jpg",
        upload_status="Completed",
        upload_type="user",
        filesize=410484,
        additional_info={"description": "Issue description", "phone_number": "919876543210"},
        sender_id="mahesh.sattala@digite.com",
        bot="682323a603ec3be7dcaa75bc",
        timestamp=datetime(2026, 2, 20, 5, 37, 17, 59000),
        media_url="https://uat-kairon-upload.s3.amazonaws.com/user_media/698431b7f85e2534c76f5034/919515991685_019c74a78760760fa2c08e4da2ce35c1_whataspp_360_885215267637065.jpeg",
        output_filename="user_media/698431b7f85e2534c76f5034/919515991685_019c74a78760760fa2c08e4da2ce35c1_whataspp_360_885215267637065.jpeg",
    ).save()

    BotSettings(
        bot=bot,
        user="mahesh.sattala@digite.com",
        whatsapp="360dialog",
        timestamp=datetime.utcnow()
    ).save()

    Channels(
        bot=bot,
        connector_type="whatsapp",
        config={
            "client_name": "dummy",
            "client_id": "dummy",
            "channel_id": "dummy",
            "api_key": "dummy_token",
            "partner_id": "dummy",
            "waba_account_id": "dummy",
            "bsp_type": "360dialog"
        },
        user="test@example.com",
        timestamp=datetime.utcnow()
    ).save()

    expected_media_bytes = b'%IMG-1.4 mock content'

    mock_buffer_value = (
        io.BytesIO(expected_media_bytes),
        "whataspp_360_885215267637065.jpg",
        ".jpg",
    )

    mock_get_buffer.return_value = mock_buffer_value

    file_stream, filename, extension = await UserMedia.get_media_bytes_from_media_id(bot, media_id)
    assert file_stream.getvalue() == expected_media_bytes
    assert filename == "whataspp_360_885215267637065.jpg"
    assert extension == ".jpg"

    UserMediaData.objects().delete()
    BotSettings.objects().delete()
    Channels.objects().delete()



@pytest.mark.asyncio
async def test_get_media_bytes_from_media_id_not_found():
    media_id = "non_existing_media_id"
    bot = "682323a603ec3be7dcaa75bc"

    with pytest.raises(AppException) as exc_info:
        await UserMedia.get_media_bytes_from_media_id(bot, media_id)

    assert str(exc_info.value) == f"UserMediaData not found for media_id: {media_id}"


@pytest.mark.asyncio
@patch("kairon.shared.chat.user_media.UserMedia.get_media_content_buffer")
async def test_get_media_bytes_from_media_id_file_stream_not_found(mock_get_buffer):
    media_id = "0196c9efbf547b81a66ba2af7b72d5ba"
    bot = "682323a603ec3be7dcaa75bc"

    UserMediaData(
        media_id=media_id,
        filename="whataspp_360_885215267637065.jpg",
        extension=".jpg",
        upload_status="Completed",
        upload_type="user",
        filesize=410484,
        additional_info={"description": "Issue description", "phone_number": "919876543210"},
        sender_id="mahesh.sattala@digite.com",
        bot="682323a603ec3be7dcaa75bc",
        timestamp=datetime(2026, 2, 20, 5, 37, 17, 59000),
        media_url="https://uat-kairon-upload.s3.amazonaws.com/user_media/698431b7f85e2534c76f5034/919515991685_019c74a78760760fa2c08e4da2ce35c1_whataspp_360_885215267637065.jpeg",
        output_filename="user_media/698431b7f85e2534c76f5034/919515991685_019c74a78760760fa2c08e4da2ce35c1_whataspp_360_885215267637065.jpeg",
    ).save()

    BotSettings(
        bot=bot,
        user="mahesh.sattala@digite.com",
        whatsapp="360dialog",
        timestamp=datetime.utcnow()
    ).save()

    Channels(
        bot=bot,
        connector_type="whatsapp",
        config={
            "client_name": "dummy",
            "client_id": "dummy",
            "channel_id": "dummy",
            "api_key": "dummy_token",
            "partner_id": "dummy",
            "waba_account_id": "dummy",
            "bsp_type": "360dialog"
        },
        user="test@example.com",
        timestamp=datetime.utcnow()
    ).save()

    mock_get_buffer.return_value = (None, None, None)

    with pytest.raises(AppException) as exc_info:
        await UserMedia.get_media_bytes_from_media_id(bot, media_id)

    assert str(exc_info.value) == "File stream not found"

    UserMediaData.objects().delete()
    BotSettings.objects().delete()
    Channels.objects().delete()


@pytest.mark.asyncio
async def test_user_media_data_channel_field():
    bot = "test-bot-channel-field"
    media_id = "channel-field-test-id"
    filename = "report.pdf"
    sender_id = "user-789"

    UserMedia.create_user_media_data(bot, media_id, filename, sender_id, channel="mail")

    doc = UserMediaData.objects(media_id=media_id).get()
    assert doc.channel == "mail"
    UserMediaData.objects(media_id=media_id).delete()


@pytest.mark.parametrize("filename,allowed,suffix", [
    ("voice.ogg", [".ogg"], ".ogg"),
    ("voice.oga", [".oga"], ".oga"),
    ("voice.opus", [".opus"], ".opus"),
    ("VOICE.OGG", [".ogg"], ".ogg"),
    ("voice.mp3", [".mp3"], ".mp3"),
])
@patch("kairon.shared.chat.user_media.UserMedia.mark_user_media_data_upload_done")
@patch("kairon.shared.chat.user_media.CloudUtility.upload_file_bytes", return_value="uploaded_url")
def test_save_media_content_audio_keeps_extension(mock_upload, mock_done, filename, allowed, suffix):
    url = UserMedia.save_media_content("bot", "user", "mid", b"audio", filename,
                                       bucket="b", root_dir="r", allowed_extensions=allowed)
    assert url == "uploaded_url"
    out = mock_done.call_args.kwargs["output_filename"]
    assert out.lower().endswith(suffix)
    assert out.startswith("r/bot/user_mid_")
    assert mock_upload.call_args.args[2] == out
    assert mock_done.call_args.kwargs["filesize"] == 5


@patch("kairon.shared.chat.user_media.CloudUtility.upload_file_bytes")
def test_save_media_content_audio_rejected_when_not_allowed(mock_upload):
    with pytest.raises(AppException, match="Only"):
        UserMedia.save_media_content("bot", "user", "mid", b"x", "voice.ogg",
                                     bucket="b", root_dir="r", allowed_extensions=[".mp3"])
    mock_upload.assert_not_called()


@pytest.mark.parametrize("mime,allowed", [
    ("audio/ogg", [".oga"]),
    ("audio/ogg; codecs=opus", [".oga"]),
    ("audio/ogg", [".opus"]),
    ("audio/opus", [".opus"]),
    ("audio/opus", [".oga"]),
    ("audio/ogg", [".ogg"]),
])
@patch("kairon.shared.chat.user_media.UserMedia.mark_user_media_data_upload_done")
@patch("kairon.shared.chat.user_media.CloudUtility.upload_file_bytes", return_value="url")
def test_guessed_extension_passes_validation(mock_upload, mock_done, mime, allowed):
    ext = Utility.guess_media_extension(mime, allowed)
    assert ext in allowed
    UserMedia.save_media_content("bot", "user", "mid", b"x", f"whatsapp_meta_1{ext}",
                                 bucket="b", root_dir="r", allowed_extensions=allowed)
    mock_upload.assert_called_once()
    assert mock_done.call_args.kwargs["output_filename"].endswith(ext)


class TestGuessMediaExtension:

    @pytest.mark.parametrize("mime,allowed,expected", [
        ("audio/ogg", [".OGA"], ".oga"),
        ("audio/ogg", [], ".ogg"),
        ("audio/ogg", [".oga", ".opus"], ".oga"),
        ("audio/mpeg", [".opus"], ".mp3"),
        ("audio/amr", [".oga"], ".amr"),
        ("application/x-unknown-thing", [".oga"], ""),
        (None, [".oga"], ""),
    ])
    def test_guess_media_extension_edge_cases(self, mime, allowed, expected):
        assert Utility.guess_media_extension(mime, allowed) == expected

    def test_guess_media_extension_reads_default_allowlist(self):
        with patch.object(Utility, "environment", {"storage": {"user_media": {"allowed_extensions": [".oga"]}}}):
            assert Utility.guess_media_extension("audio/ogg") == ".oga"

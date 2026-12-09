from fastapi import APIRouter, Path, Security

from kairon.api.models import Response, KmsEntryRequest, KmsEntryChangeRequest, KmsItemRequest
from kairon.shared.auth import Authentication
from kairon.shared.constants import ADMIN_ACCESS
from kairon.shared.kms.processor import KmsManagerProcessor
from kairon.shared.models import User

router = APIRouter()


@router.get("/identity", response_model=Response)
async def get_kairon_identities(current_user: User = Security(Authentication.get_current_user_and_bot, scopes=ADMIN_ACCESS)):
    """
    Kairon identities the customer must authorize on the key
    """
    return Response(data=KmsManagerProcessor.kairon_identities())


@router.get("", response_model=Response)
async def get_kms_entry(current_user: User = Security(Authentication.get_current_user_and_bot, scopes=ADMIN_ACCESS)):
    """
    Key setup and secret items (never values) of the bot's KMS manager entry
    """
    return Response(data=KmsManagerProcessor.view_entry(current_user.get_bot(), current_user.get_user()))


@router.post("", response_model=Response)
async def create_kms_entry(
    request_data: KmsEntryRequest,
    current_user: User = Security(Authentication.get_current_user_and_bot, scopes=ADMIN_ACCESS),
):
    """
    Create the bot's KMS manager entry with the customer's key setup
    """
    KmsManagerProcessor.create_entry(current_user.get_bot(), current_user.get_user(), **request_data.dict())
    return Response(message="KMS manager entry created")


@router.put("", response_model=Response)
async def change_kms_entry(
    request_data: KmsEntryChangeRequest,
    current_user: User = Security(Authentication.get_current_user_and_bot, scopes=ADMIN_ACCESS),
):
    """
    Change the key setup. With items present only the customer identity can change.
    """
    KmsManagerProcessor.change_setup(current_user.get_bot(), current_user.get_user(), **request_data.dict())
    return Response(message="KMS manager entry updated")


@router.delete("", response_model=Response)
async def remove_kms_entry(current_user: User = Security(Authentication.get_current_user_and_bot, scopes=ADMIN_ACCESS)):
    """
    Remove the entry and erase all its secret items
    """
    KmsManagerProcessor.remove_entry(current_user.get_bot(), current_user.get_user())
    return Response(message="KMS manager entry removed")


@router.put("/secrets", response_model=Response)
async def put_kms_secret(
    request_data: KmsItemRequest,
    current_user: User = Security(Authentication.get_current_user_and_bot, scopes=ADMIN_ACCESS),
):
    """
    Add or replace the secret for an LLM type and field (api_key or token)
    """
    KmsManagerProcessor.put_item(current_user.get_bot(), current_user.get_user(), **request_data.dict())
    return Response(message="Secret saved")


@router.delete("/secrets/{llm_type}/{field}", response_model=Response)
async def delete_kms_secret(
    llm_type: str = Path(description="LLM type", examples=["openai"]),
    field: str = Path(description="api_key or token", examples=["api_key"]),
    current_user: User = Security(Authentication.get_current_user_and_bot, scopes=ADMIN_ACCESS),
):
    """
    Delete the secret for an LLM type and field
    """
    KmsManagerProcessor.delete_item(current_user.get_bot(), current_user.get_user(), llm_type, field)
    return Response(message="Secret deleted")

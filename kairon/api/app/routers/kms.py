from fastapi import APIRouter, Depends

from kairon.api.models import Response, CustomerKmsConfigRequest, CustomerKmsConfigChangeRequest
from kairon.shared.auth import Authentication
from kairon.shared.kms.migration import SecretMigration
from kairon.shared.kms.processor import CustomerKmsProcessor
from kairon.shared.models import User

router = APIRouter()


@router.get("/identity", response_model=Response)
async def get_kairon_identities(current_user: User = Depends(Authentication.get_current_user)):
    """
    Kairon identities the customer must authorize on the key
    """
    return Response(data=CustomerKmsProcessor.kairon_identities())


@router.get("/config", response_model=Response)
async def get_kms_config(current_user: User = Depends(Authentication.get_current_user)):
    """
    Customer-owned KMS key configuration of the account
    """
    return Response(data=CustomerKmsProcessor.view_config(current_user.account))


@router.post("/config", response_model=Response)
async def create_kms_config(
    request_data: CustomerKmsConfigRequest, current_user: User = Depends(Authentication.get_current_user)
):
    """
    Configure the customer-owned KMS key of the account (account admin only)
    """
    CustomerKmsProcessor.create_config(current_user.account, current_user.get_user(), **request_data.dict())
    return Response(message="Key configuration saved")


@router.put("/config", response_model=Response)
async def change_kms_config(
    request_data: CustomerKmsConfigChangeRequest, current_user: User = Depends(Authentication.get_current_user)
):
    """
    Change the customer-owned KMS key configuration (account admin only)
    """
    CustomerKmsProcessor.change_config(current_user.account, current_user.get_user(), **request_data.dict())
    return Response(message="Key configuration updated")


@router.delete("/config", response_model=Response)
async def remove_kms_config(current_user: User = Depends(Authentication.get_current_user)):
    """
    Start removal of the customer-owned KMS key configuration (account admin only).
    The configuration is removed at once when no secret depends on it, otherwise it drains.
    """
    result = CustomerKmsProcessor.remove_config(current_user.account, current_user.get_user())
    return Response(data=result, message="Key configuration removed" if result["state"] == "removed" else "Key configuration is draining")


@router.get("/migration/status", response_model=Response)
async def get_migration_status(current_user: User = Depends(Authentication.get_current_user)):
    """
    Legacy-scheme secrets still stored for the account, per secret type (account admin only)
    """
    return Response(data=SecretMigration.status(current_user.account, current_user.get_user()))


@router.post("/config/draining/cancel", response_model=Response)
async def cancel_kms_draining(current_user: User = Depends(Authentication.get_current_user)):
    """
    Cancel removal and return a draining key configuration to active (account admin only)
    """
    CustomerKmsProcessor.cancel_removal(current_user.account, current_user.get_user())
    return Response(message="Key configuration is active again")


@router.post("/migration/move-back", response_model=Response)
async def move_back_to_legacy(current_user: User = Depends(Authentication.get_current_user)):
    """
    Move customer-key secrets back to the legacy scheme while the configuration is draining (account admin only)
    """
    return Response(data=SecretMigration.move_back(current_user.account, current_user.get_user()))

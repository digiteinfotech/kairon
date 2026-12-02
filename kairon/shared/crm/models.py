from typing import Optional

from pydantic import BaseModel, Extra, validator

from kairon.shared.crm.constants import (
    EMAIL_PATTERN, MAX_EMAIL_LENGTH, MAX_NAME_LENGTH, MAX_REASON_LENGTH, NAME_PATTERN, PHONE_PATTERN,
)


class LeadFields(BaseModel):
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    company: Optional[str] = None

    class Config:
        extra = Extra.ignore   # unknown keys are dropped, never forwarded

    @validator("first_name", "last_name", pre=True)
    def validate_name(cls, v):
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("must be a string or null")
        v = v.strip()
        return v[:MAX_NAME_LENGTH] if v and NAME_PATTERN.match(v) else None

    @validator("company", pre=True)
    def validate_company(cls, v):
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("must be a string or null")
        return v.strip()[:MAX_NAME_LENGTH] or None    # company names may hold digits and symbols (3M, AT&T)

    @validator("email", pre=True)
    def validate_email(cls, v):
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("email must be a string or null")
        v = v.strip().lower()
        return v if v and len(v) <= MAX_EMAIL_LENGTH and EMAIL_PATTERN.match(v) else None

    @validator("phone", pre=True)
    def validate_phone(cls, v):
        if v is None:
            return None
        if not isinstance(v, (str, int)):
            raise ValueError("phone must be a string or null")
        v = str(v).strip()
        return v if PHONE_PATTERN.match(v) else None


class QualificationResult(BaseModel):
    qualifies_as_lead: bool
    confidence: float
    reason: str
    lead_fields: LeadFields = LeadFields()

    class Config:
        extra = Extra.ignore

    @validator("lead_fields", pre=True)
    def validate_lead_fields(cls, v):
        return LeadFields() if v is None else v    # a non-lead often comes back with null

    @validator("qualifies_as_lead", pre=True)
    def validate_strict_bool(cls, v):
        if v is True or v is False:
            return v
        raise ValueError("qualifies_as_lead must be a JSON boolean")

    @validator("confidence", pre=True)
    def validate_confidence(cls, v):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("confidence must be a number")
        if not 0.0 <= float(v) <= 1.0:
            raise ValueError("confidence must be between 0 and 1")
        return float(v)

    @validator("reason", pre=True)
    def validate_reason(cls, v):
        if not isinstance(v, str) or not v.strip():
            raise ValueError("reason is required")
        return v.strip()[:MAX_REASON_LENGTH]

"""Public Pydantic v2 schemas and contracts for the crm module."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

LeadSource = Literal["website", "referral", "outbound", "event", "other"]
LeadStage = Literal["new", "qualified", "proposal", "won", "lost"]
ActivityType = Literal["note", "call", "email", "meeting", "stage_change", "sale_invoiced"]


class LeadCreate(BaseModel):
    lead_number: str = Field(min_length=1, max_length=64)
    company_name: str = Field(min_length=1, max_length=180)
    contact_name: str = Field(min_length=1, max_length=160)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=64)
    source: LeadSource = "website"
    expected_value: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"), decimal_places=2)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    partner_id: uuid.UUID | None = None
    partner_code: str | None = Field(default=None, max_length=64)
    initial_note: str = Field(default="", max_length=500)

    @field_validator("lead_number", "currency", mode="before")
    @classmethod
    def normalize_upper(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("partner_code", mode="before")
    @classmethod
    def normalize_partner_code(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip().upper()
            return stripped or None
        return value

    @field_validator("company_name", "contact_name", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class LeadStageUpdate(BaseModel):
    stage: LeadStage
    note: str = Field(default="", max_length=500)


class ActivityCreate(BaseModel):
    activity_type: Literal["note", "call", "email", "meeting"] = "note"
    summary: str = Field(min_length=1, max_length=500)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("summary", mode="before")
    @classmethod
    def strip_summary(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class ActivityEntryRead(BaseModel):
    activity_id: uuid.UUID
    activity_type: ActivityType
    summary: str
    actor_email: str | None = None
    occurred_at: datetime
    metadata: dict[str, Any] = Field(default_factory=dict)


class LeadRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    lead_number: str
    company_name: str
    contact_name: str
    email: str | None
    phone: str | None
    source: LeadSource
    stage: LeadStage
    expected_value: Decimal
    currency: str
    partner_id: uuid.UUID | None
    partner_code: str | None
    activity_count: int = 0
    created_at: datetime
    updated_at: datetime


class CrmPartnerProjectionRead(BaseModel):
    partner_id: uuid.UUID
    code: str
    name: str
    partner_type: str
    synced_at: datetime


class CrmOrderProjectionRead(BaseModel):
    order_id: uuid.UUID
    order_number: str
    customer_id: uuid.UUID
    customer_code: str
    customer_name: str
    total_amount: str
    currency: str
    synced_at: datetime

"""Beanie / MongoDB documents owned exclusively by master_data."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import Field

from core.database.mongo import UUID7Document


class ItemAttributesDocument(UUID7Document):
    """Flexible, evolving product attributes and tags stored in MongoDB."""

    item_id: uuid.UUID
    tenant_id: uuid.UUID
    attributes: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    extra_metadata: dict[str, Any] = Field(default_factory=dict)

    class Settings:
        name = "md_item_attributes"
        indexes: tuple[str, ...] = ("item_id", "tenant_id")


class PartnerProfileDocument(UUID7Document):
    """Flexible partner profile extensions, custom fields, and notes in MongoDB."""

    partner_id: uuid.UUID
    tenant_id: uuid.UUID
    attributes: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    notes: list[dict[str, Any]] = Field(default_factory=list)

    class Settings:
        name = "md_partner_profiles"
        indexes: tuple[str, ...] = ("partner_id", "tenant_id")

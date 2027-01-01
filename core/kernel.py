"""Core kernel: module manifest schema and dynamic module registry (Phase 2)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class ModuleManifest:
    """Declarative metadata contract exposed by every pluggable Coreloom module."""

    name: str
    label: str
    icon: str
    route_prefix: str
    permissions: tuple[str, ...] = ()
    event_subscribers: dict[str, str] = field(default_factory=dict)
    register_ui: Callable[[Any], None] | None = None
    register_routes: Callable[[Any], None] | None = None
    pg_models_module: str | None = None
    mongo_documents_module: str | None = None

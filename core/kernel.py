"""Core kernel: module manifest schema and config-driven dynamic ModuleRegistry."""

from __future__ import annotations

import importlib
import inspect
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from beanie import Document

from core.rbac import CORE_PERMISSIONS

if TYPE_CHECKING:
    from fastapi import FastAPI

    from core.events import EventBus

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ModuleManifest:
    """Declarative metadata contract exposed by every pluggable Coreloom module."""

    name: str
    label: str
    icon: str
    route_prefix: str
    description: str = ""
    permissions: tuple[str, ...] = ()
    event_subscribers: dict[str, str] = field(default_factory=dict)
    register_ui: Callable[[Any], None] | None = None
    register_routes: Callable[[FastAPI], None] | None = None
    pg_models_module: str | None = None
    mongo_documents_module: str | None = None


def _resolve_callable(dotted_path: str) -> Callable[..., Any]:
    """Import and return a callable given its `package.module.func` path."""
    module_path, _, attr_name = dotted_path.rpartition(".")
    if not module_path or not attr_name:
        raise ValueError(f"Invalid dotted callable path: '{dotted_path}'")
    module = importlib.import_module(module_path)
    target = getattr(module, attr_name)
    if not callable(target):
        raise TypeError(f"Resolved target '{dotted_path}' is not callable")
    return target


class ModuleRegistry:
    """Discovers, validates, and wires enabled domain modules at startup."""

    def __init__(self) -> None:
        self._modules: dict[str, ModuleManifest] = {}

    @property
    def modules(self) -> list[ModuleManifest]:
        """Return enabled modules in registration order."""
        return list(self._modules.values())

    def get(self, name: str) -> ModuleManifest | None:
        return self._modules.get(name)

    def register(self, manifest: ModuleManifest) -> None:
        if manifest.name in self._modules:
            raise ValueError(f"Duplicate module manifest name: '{manifest.name}'")
        self._modules[manifest.name] = manifest

    def discover_and_load(self, enabled_modules: Sequence[str]) -> list[ModuleManifest]:
        """Load manifests strictly for modules listed in `enabled_modules`."""
        loaded: list[ModuleManifest] = []
        for module_name in enabled_modules:
            normalized = module_name.strip()
            if not normalized:
                continue
            manifest_mod = importlib.import_module(f"modules.{normalized}.manifest")
            manifest = getattr(manifest_mod, "MANIFEST", None)
            if not isinstance(manifest, ModuleManifest):
                raise TypeError(
                    f"modules.{normalized}.manifest must expose a ModuleManifest named MANIFEST"
                )
            if manifest.name != normalized:
                raise ValueError(
                    f"Manifest name '{manifest.name}' does not match module folder '{normalized}'"
                )
            self.register(manifest)
            loaded.append(manifest)
            logger.info("Loaded module manifest: %s (%s)", manifest.name, manifest.route_prefix)
        return loaded

    def all_permissions(self) -> list[str]:
        """Return core permissions plus all permissions declared by enabled modules."""
        codes: list[str] = list(CORE_PERMISSIONS)
        for manifest in self._modules.values():
            codes.extend(manifest.permissions)
        return sorted(set(codes))

    def collect_pg_models(self) -> list[str]:
        """Import SQLAlchemy model modules for every enabled module."""
        imported: list[str] = []
        for manifest in self._modules.values():
            if manifest.pg_models_module:
                importlib.import_module(manifest.pg_models_module)
                imported.append(manifest.pg_models_module)
        return imported

    def collect_mongo_documents(self) -> list[type[Document]]:
        """Discover Beanie `Document` subclasses declared by enabled modules."""
        docs: list[type[Document]] = []
        for manifest in self._modules.values():
            if not manifest.mongo_documents_module:
                continue
            module = importlib.import_module(manifest.mongo_documents_module)
            for _attr, obj in inspect.getmembers(module, inspect.isclass):
                if (
                    issubclass(obj, Document)
                    and obj is not Document
                    and obj.__module__ == module.__name__
                ):
                    docs.append(obj)
        return docs

    def register_routes(self, app: FastAPI) -> None:
        """Mount FastAPI routers exposed by enabled modules."""
        for manifest in self._modules.values():
            if manifest.register_routes is not None:
                manifest.register_routes(app)

    def register_ui(self, shell: Any) -> None:
        """Mount NiceGUI pages exposed by enabled modules."""
        for manifest in self._modules.values():
            if manifest.register_ui is not None:
                manifest.register_ui(shell)

    def bind_event_subscribers(self, event_bus: EventBus, *, strict: bool = False) -> int:
        """Resolve and subscribe module event handlers onto the EventBus.

        When `strict=False`, missing handler stubs (e.g., modules not yet implemented)
        are logged and skipped rather than blocking startup.
        """
        bound = 0
        for manifest in self._modules.values():
            for event_type, handler_path in manifest.event_subscribers.items():
                try:
                    handler = _resolve_callable(handler_path)
                except (ImportError, AttributeError, ValueError, TypeError) as exc:
                    if strict:
                        raise
                    logger.warning(
                        "Skipping unresolved subscriber '%s' for event '%s' in module '%s': %s",
                        handler_path,
                        event_type,
                        manifest.name,
                        exc,
                    )
                    continue
                event_bus.subscribe(event_type, handler)
                bound += 1
        return bound

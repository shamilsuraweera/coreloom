"""Reusable NiceGUI UI components for Coreloom views."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from nicegui import ui


def page_header(title: str, subtitle: str = "") -> None:
    """Render a consistent page heading with optional subtitle."""
    with ui.column().classes("gap-0 mb-4"):
        ui.label(title).classes("text-2xl font-semibold text-slate-900")
        if subtitle:
            ui.label(subtitle).classes("text-sm text-slate-500")


def kpi_card(label: str, value: str | int, icon: str = "analytics", hint: str = "") -> None:
    """Render a compact KPI metric card."""
    with ui.card().classes("p-4 min-w-[200px] flex-1 shadow-sm border border-slate-200"):
        with ui.row().classes("items-center justify-between w-full"):
            ui.label(label).classes("text-xs font-medium uppercase tracking-wide text-slate-500")
            ui.icon(icon, size="sm").classes("text-indigo-600")
        ui.label(str(value)).classes("text-3xl font-bold text-slate-900 mt-1")
        if hint:
            ui.label(hint).classes("text-xs text-slate-500 mt-1")


def status_badge(label: str, *, color: str = "primary") -> ui.badge:
    """Render a pill status badge."""
    return ui.badge(label, color=color).classes("px-2 py-0.5 text-xs font-medium")


def empty_state(icon: str, title: str, message: str) -> None:
    """Render a centered empty-state panel."""
    with ui.card().classes("w-full items-center p-10 text-center bg-slate-50 border border-dashed"):
        ui.icon(icon, size="lg").classes("text-slate-400")
        ui.label(title).classes("text-lg font-medium text-slate-700 mt-2")
        ui.label(message).classes("text-sm text-slate-500")


def data_table(
    *,
    columns: Sequence[dict[str, Any]],
    rows: Sequence[dict[str, Any]],
    row_key: str = "id",
    pagination: int = 15,
) -> ui.table:
    """Render a styled NiceGUI data table."""
    return ui.table(
        columns=list(columns),
        rows=list(rows),
        row_key=row_key,
        pagination=pagination,
    ).classes("w-full shadow-sm")


def notify_success(message: str) -> None:
    ui.notify(message, type="positive", position="top-right")


def notify_error(message: str) -> None:
    ui.notify(message, type="negative", position="top-right")


def confirm_dialog(
    *,
    title: str,
    message: str,
    on_confirm: Callable[[], Any],
    confirm_label: str = "Confirm",
) -> ui.dialog:
    """Build a reusable confirmation dialog."""
    with ui.dialog() as dialog, ui.card().classes("min-w-[360px] p-5"):
        ui.label(title).classes("text-lg font-semibold")
        ui.label(message).classes("text-sm text-slate-600 my-2")
        with ui.row().classes("justify-end w-full gap-2 mt-4"):
            ui.button("Cancel", on_click=dialog.close).props("flat")

            def _handle_confirm() -> None:
                dialog.close()
                on_confirm()

            ui.button(confirm_label, on_click=_handle_confirm, color="primary")
    return dialog

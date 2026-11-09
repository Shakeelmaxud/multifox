"""Licence dialog: status, activation, key change.

No login wall anywhere: the app opens straight into the free tier. This
dialog appears when the user tries to create a 6th profile on the free
tier, or opens it from the rail (Licence). The key IS the login — there is
no username/password and no account creation.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from datetime import datetime, timezone

import flet as ft

from ...core.strings import get_string
from ...services.licence import FREE_PROFILE_LIMIT, OFFLINE_GRACE_DAYS, LicenceService
from ...services.licence.keys import parse_key
from ..theme.colors import COLORS, FONT_BOLD, FONT_DATA, FONT_SEMIBOLD
from ..theme.styles import (
    ACCENT_STYLE,
    DIALOG_ACTIONS_PADDING,
    DIALOG_CONTENT_PADDING,
    DIALOG_SHAPE,
    DIALOG_TITLE_PADDING,
    DLG_FIELD_KWARGS,
    OUTLINE_STYLE,
    status_card,
)


def _grace_days_left(status: dict) -> int | None:
    """Days of offline grace left, from the last successful verification."""
    raw = status.get("last_verified_at")
    if not raw:
        return None
    try:
        verified = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if verified.tzinfo is None:
        verified = verified.replace(tzinfo=timezone.utc)
    elapsed_days = (datetime.now(timezone.utc) - verified).days
    return max(0, OFFLINE_GRACE_DAYS - elapsed_days)


def _status_line(status: dict) -> tuple[str, str]:
    """(status label, expiry label) for the status dict."""
    state = status.get("status") or "free"
    expiry = status.get("expiry")
    if state == "pro":
        return get_string("licence_active"), expiry or "—"
    if state == "expired":
        return (
            get_string("licence_expired", date=expiry or "?"),
            expiry or "—",
        )
    if state == "locked":
        if status.get("server_status") == "duplicated":
            return get_string("licence_duplicated"), expiry or "—"
        return get_string("licence_revoked"), expiry or "—"
    # "free" and "grace_expired" both run on the free tier; grace gets its
    # own notice line below.
    return get_string("licence_free"), expiry or "—"


def open_licence_dialog(
    page: ft.Page,
    licence_service: LicenceService,
    profile_count: int,
    on_activated: Callable[[], None] | None = None,
    on_changed: Callable[[], None] | None = None,
) -> None:
    key_field = ft.TextField(
        hint_text=get_string("licence_enter_key"),
        text_style=ft.TextStyle(font_family=FONT_DATA, size=13),
        **DLG_FIELD_KWARGS,
    )
    message = ft.Text("", size=12.5, color=COLORS["error"], visible=False)
    body = ft.Column(spacing=4, tight=True)

    def render() -> None:
        status = licence_service.status()
        state_label, expiry_label = _status_line(status)
        limit = "∞" if status.get("tier") == "pro" else str(FREE_PROFILE_LIMIT)
        rows: list[ft.Control] = [
            _row(get_string("licence_status"), state_label),
            _row(get_string("licence_expiry"), expiry_label),
            _row(
                get_string("licence_profiles_used", used=profile_count, limit=limit),
                "",
            ),
        ]
        if status.get("status") == "grace_expired":
            days = _grace_days_left(status)
            rows.append(
                ft.Container(
                    margin=ft.Margin.only(top=8),
                    padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                    border_radius=10,
                    border=ft.Border.all(1, COLORS["warning"]),
                    bgcolor=COLORS["warn_tint"],
                    content=ft.Text(
                        get_string(
                            "licence_offline_grace",
                            days=days if days is not None else OFFLINE_GRACE_DAYS,
                        ),
                        size=12.5,
                        color=COLORS["warn_text"],
                    ),
                )
            )
        body.controls = rows
        is_pro = status.get("tier") == "pro"
        activate_btn.visible = True
        activate_btn.text = (
            get_string("licence_change_key") if is_pro else get_string("licence_activate")
        )
        deactivate_btn.visible = is_pro
        message.visible = False
        with contextlib.suppress(Exception):
            page.update()

    def say(text: str, color: str) -> None:
        message.value = text
        message.color = color
        message.visible = True
        with contextlib.suppress(Exception):
            page.update()

    def on_activate(_: ft.ControlEvent) -> None:
        key = (key_field.value or "").strip()
        if not key:
            key_field.focus()
            return
        result = licence_service.activate(key)
        if not result["ok"]:
            error = result["error"]
            if error == "expired_key":
                try:
                    date = parse_key(key)["payload"]["expiry"]
                except Exception:  # noqa: BLE001 - display fallback
                    date = "?"
                say(get_string("licence_expired", date=date), COLORS["error"])
            elif error == "duplicated":
                say(get_string("licence_duplicated"), COLORS["error"])
            elif error == "revoked":
                say(get_string("licence_revoked"), COLORS["error"])
            else:
                say(get_string("licence_invalid_key"), COLORS["error"])
            return
        status = result["status"]
        if on_changed is not None:
            on_changed()
        if on_activated is not None:
            page.pop_dialog()
            on_activated()
            return
        render()
        if result["server"] == "unreachable":
            days = _grace_days_left(status)
            say(
                get_string(
                    "licence_offline_grace",
                    days=days if days is not None else OFFLINE_GRACE_DAYS,
                ),
                COLORS["warning"],
            )
        else:
            say(
                get_string("licence_activated", date=status.get("expiry") or "?"),
                COLORS["success"],
            )

    def on_deactivate(_: ft.ControlEvent) -> None:
        licence_service.deactivate()
        key_field.value = ""
        if on_changed is not None:
            on_changed()
        render()

    activate_btn = ft.Button(
        get_string("licence_activate"),
        icon=ft.Icons.KEY_OUTLINED,
        style=ACCENT_STYLE,
        on_click=on_activate,
    )
    deactivate_btn = ft.Button(
        get_string("licence_deactivate"),
        style=OUTLINE_STYLE,
        visible=False,
        on_click=on_deactivate,
    )
    dlg = ft.AlertDialog(
        modal=True,
        bgcolor=COLORS["card_bg"],
        shape=DIALOG_SHAPE,
        title_padding=DIALOG_TITLE_PADDING,
        content_padding=DIALOG_CONTENT_PADDING,
        actions_padding=DIALOG_ACTIONS_PADDING,
        title=ft.Column(
            spacing=4,
            tight=True,
            controls=[
                ft.Text(
                    get_string("licence_title"),
                    size=19,
                    font_family=FONT_BOLD,
                    color=COLORS["text_main"],
                ),
                ft.Text(
                    get_string("licence_free_limit_notice"),
                    size=13.5,
                    color=COLORS["text_sub"],
                ),
            ],
        ),
        content=ft.Container(
            width=460,
            content=ft.Column(
                tight=True,
                spacing=4,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                controls=[
                    status_card(body),
                    ft.Container(height=8),
                    key_field,
                    message,
                    ft.Row(spacing=8, controls=[activate_btn, deactivate_btn]),
                ],
            ),
        ),
        actions=[
            ft.TextButton(
                get_string("close_btn"),
                style=ft.ButtonStyle(color=COLORS["text_sub"]),
                on_click=lambda _: page.pop_dialog(),
            ),
        ],
    )
    render()
    page.show_dialog(dlg)


def _row(label: str, value: str) -> ft.Row:
    return ft.Row(
        spacing=8,
        controls=[
            ft.Text(label, size=13.5, font_family=FONT_SEMIBOLD, color=COLORS["text_sub"]),
            ft.Text(
                value,
                size=13.5,
                font_family=FONT_DATA if value else None,
                color=COLORS["text_main"],
                expand=True,
            ),
        ],
    )

"""Vault dialogs: the start-up lock screen and the Vault settings dialog.

* :func:`open_vault_lock_dialog` — shown on app start when a vault
  exists and is locked (blocks the UI until unlocked), or on first run
  when no vault exists yet (offers to set a master password, with a
  Skip path that runs without a vault — proxy passwords then stay in
  ``profiles.json`` in plain text, and Settings says so).
* :func:`open_vault_dialog` — the Vault section: status, set/change
  master password, lock now, reset vault (with confirmation).

The master password is never logged and never leaves these dialogs
except as an argument to ``VaultService`` methods.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable

import flet as ft

from ...core.strings import get_string
from ...services.vault import MIN_PASSWORD_LENGTH, VaultService
from ...services.vault.service import VaultLockedError, VaultPasswordError
from ..theme.colors import COLORS, FONT_BOLD, FONT_DATA, FONT_SEMIBOLD
from ..theme.styles import (
    ACCENT_STYLE,
    DIALOG_ACTIONS_PADDING,
    DIALOG_CONTENT_PADDING,
    DIALOG_SHAPE,
    DIALOG_TITLE_PADDING,
    DLG_FIELD_KWARGS,
    ERROR_STYLE,
    OUTLINE_STYLE,
    status_card,
)
from .confirm import open_confirm_dialog


def _migrate(vault_service: VaultService, profile_manager) -> int:
    """Move proxy credentials into the vault; returns the count moved."""
    if profile_manager is None:
        return 0
    try:
        return vault_service.migrate_profiles(profile_manager)["count"]
    except Exception:  # noqa: BLE001 - migration must never break unlock
        return 0


def _password_field(hint: str) -> ft.TextField:
    return ft.TextField(
        hint_text=hint,
        password=True,
        can_reveal_password=True,
        text_style=ft.TextStyle(font_family=FONT_DATA, size=13),
        **DLG_FIELD_KWARGS,
    )


def open_vault_lock_dialog(
    page: ft.Page,
    vault_service: VaultService,
    profile_manager=None,
    on_done: Callable[[], None] | None = None,
) -> None:
    """Blocking start-up dialog. No dismiss path while a vault exists and
    is locked; on first run the user may Skip and run without a vault."""
    exists = vault_service.exists
    message = ft.Text("", size=12.5, color=COLORS["error"], visible=False)

    def say(text: str, color: str) -> None:
        message.value = text
        message.color = color
        message.visible = True
        with contextlib.suppress(Exception):
            page.update()

    def finish() -> None:
        page.pop_dialog()
        if on_done is not None:
            on_done()

    if exists:
        pw_field = _password_field(get_string("vault_enter_password"))

        def on_unlock(_: ft.ControlEvent) -> None:
            password = pw_field.value or ""
            if not password:
                pw_field.focus()
                return
            try:
                vault_service.unlock(password)
            except VaultPasswordError:
                say(get_string("vault_wrong_password"), COLORS["error"])
                pw_field.value = ""
                pw_field.focus()
                return
            except Exception as e:  # noqa: BLE001 - show, don't strand the user
                say(str(e), COLORS["error"])
                return
            moved = _migrate(vault_service, profile_manager)
            if moved:
                say(get_string("vault_migrated", count=moved), COLORS["success"])
            finish()

        content_controls: list[ft.Control] = [
            ft.Text(get_string("vault_locked_notice"), size=13.5, color=COLORS["text_sub"]),
            ft.Container(height=8),
            pw_field,
            message,
            ft.Text(get_string("vault_forgot_note"), size=12, color=COLORS["text_sub"]),
        ]
        actions = [
            ft.Button(
                get_string("vault_unlock"),
                icon=ft.Icons.LOCK_OPEN,
                style=ACCENT_STYLE,
                on_click=on_unlock,
            ),
        ]
        title = get_string("vault_title")
    else:
        pw_field = _password_field(get_string("vault_master_password"))
        confirm_field = _password_field(get_string("vault_confirm_password"))

        def on_create(_: ft.ControlEvent) -> None:
            password = pw_field.value or ""
            confirm = confirm_field.value or ""
            if len(password) < MIN_PASSWORD_LENGTH:
                say(get_string("vault_password_too_short"), COLORS["error"])
                return
            if password != confirm:
                say(get_string("vault_passwords_mismatch"), COLORS["error"])
                return
            try:
                vault_service.create(password)
            except Exception as e:  # noqa: BLE001 - show, don't strand the user
                say(str(e), COLORS["error"])
                return
            _migrate(vault_service, profile_manager)
            finish()

        content_controls = [
            ft.Text(get_string("vault_setup_intro"), size=13.5, color=COLORS["text_sub"]),
            ft.Container(height=8),
            pw_field,
            confirm_field,
            message,
            ft.Text(get_string("vault_cookies_note"), size=12, color=COLORS["text_sub"]),
        ]
        actions = [
            ft.TextButton(get_string("vault_skip"), on_click=lambda _: finish()),
            ft.Button(
                get_string("vault_create"),
                icon=ft.Icons.LOCK_OUTLINED,
                style=ACCENT_STYLE,
                on_click=on_create,
            ),
        ]
        title = get_string("vault_setup_title")

    dlg = ft.AlertDialog(
        modal=True,
        bgcolor=COLORS["card_bg"],
        shape=DIALOG_SHAPE,
        title_padding=DIALOG_TITLE_PADDING,
        content_padding=DIALOG_CONTENT_PADDING,
        actions_padding=DIALOG_ACTIONS_PADDING,
        title=ft.Column(
            spacing=10,
            tight=True,
            controls=[
                ft.Container(
                    width=56,
                    height=56,
                    border_radius=14,
                    bgcolor=COLORS["surface_elevated"],
                    border=ft.Border.all(1, COLORS["card_border"]),
                    alignment=ft.Alignment(0, 0),
                    content=ft.Image(src="logo.png", width=40, height=40),
                ),
                ft.Text(title, size=19, font_family=FONT_BOLD, color=COLORS["text_main"]),
            ],
        ),
        content=ft.Container(
            width=460,
            content=ft.Column(tight=True, spacing=4, controls=content_controls),
        ),
        actions=actions,
    )
    page.show_dialog(dlg)


def open_vault_dialog(
    page: ft.Page,
    vault_service: VaultService,
    profile_manager=None,
    on_changed: Callable[[], None] | None = None,
) -> None:
    """Vault settings: status, set/change master password, lock, reset."""
    message = ft.Text("", size=12.5, color=COLORS["error"], visible=False)
    body = ft.Column(spacing=4, tight=True)

    def say(text: str, color: str) -> None:
        message.value = text
        message.color = color
        message.visible = True
        with contextlib.suppress(Exception):
            page.update()

    def changed() -> None:
        if on_changed is not None:
            on_changed()

    def render() -> None:
        status = vault_service.status()
        if not status["exists"]:
            state_label = get_string("vault_not_setup")
        elif status["locked"]:
            state_label = get_string("vault_locked")
        else:
            state_label = get_string("vault_unlocked")
        rows: list[ft.Control] = [
            _row(get_string("vault_status"), state_label),
            _row(
                get_string("vault_proxy_profiles", count=len(status["proxy_profiles"])),
                "",
            ),
        ]
        if status["unlocked"] and status["secrets_count"] is not None:
            rows.append(_row(get_string("vault_secrets_stored", count=status["secrets_count"]), ""))
        if not status["exists"]:
            rows.append(
                ft.Container(
                    margin=ft.Margin.only(top=8),
                    padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                    border_radius=10,
                    border=ft.Border.all(1, COLORS["warning"]),
                    bgcolor=COLORS["warn_tint"],
                    content=ft.Text(
                        get_string("vault_no_vault_warning"),
                        size=12.5,
                        color=COLORS["warn_text"],
                    ),
                )
            )
        body.controls = rows
        lock_btn.visible = status["unlocked"]
        reset_btn.visible = status["exists"]
        # No vault yet: the same form creates one (no current password).
        current_field.visible = status["exists"]
        set_btn.text = (
            get_string("vault_change_password") if status["exists"] else get_string("vault_create")
        )
        with contextlib.suppress(Exception):
            page.update()

    # -- set / change password -------------------------------------------
    current_field = _password_field(get_string("vault_current_password"))
    new_field = _password_field(get_string("vault_new_password"))
    confirm_field = _password_field(get_string("vault_confirm_password"))

    def on_set_or_change(_: ft.ControlEvent) -> None:
        new = new_field.value or ""
        confirm = confirm_field.value or ""
        if len(new) < MIN_PASSWORD_LENGTH:
            say(get_string("vault_password_too_short"), COLORS["error"])
            return
        if new != confirm:
            say(get_string("vault_passwords_mismatch"), COLORS["error"])
            return
        try:
            if not vault_service.exists:
                vault_service.create(new)
                _migrate(vault_service, profile_manager)
                say(get_string("vault_created"), COLORS["success"])
            else:
                old = current_field.value or ""
                if not old:
                    current_field.focus()
                    return
                vault_service.change_password(old, new)
                say(get_string("vault_password_changed"), COLORS["success"])
        except VaultPasswordError:
            say(get_string("vault_wrong_password"), COLORS["error"])
            return
        except VaultLockedError:
            say(get_string("vault_locked"), COLORS["error"])
            return
        except Exception as e:  # noqa: BLE001 - show the failure
            say(str(e), COLORS["error"])
            return
        current_field.value = ""
        new_field.value = ""
        confirm_field.value = ""
        changed()
        render()

    def on_lock(_: ft.ControlEvent) -> None:
        vault_service.lock()
        say(get_string("vault_locked_msg"), COLORS["success"])
        changed()
        render()

    def on_reset(_: ft.ControlEvent) -> None:
        def do_reset() -> None:
            try:
                vault_service.reset()
            except VaultLockedError:
                say(get_string("vault_locked"), COLORS["error"])
                return
            say(get_string("vault_reset_done"), COLORS["success"])
            changed()
            render()

        open_confirm_dialog(
            page,
            "",
            do_reset,
            title=get_string("vault_reset"),
            body=get_string("vault_reset_confirm"),
            action_label=get_string("vault_reset"),
            action_icon=ft.Icons.WARNING_AMBER,
        )

    change_section = ft.Column(
        tight=True,
        spacing=4,
        controls=[
            ft.Container(height=8),
            current_field,
            new_field,
            confirm_field,
            ft.Row(
                spacing=8,
                controls=[
                    ft.Button(
                        get_string("vault_change_password"),
                        icon=ft.Icons.KEY_OUTLINED,
                        style=ACCENT_STYLE,
                        on_click=on_set_or_change,
                    ),
                ],
            ),
        ],
    )
    set_btn = change_section.controls[4].controls[0]
    lock_btn = ft.Button(
        get_string("vault_lock_now"),
        icon=ft.Icons.LOCK_OUTLINED,
        style=OUTLINE_STYLE,
        on_click=on_lock,
    )
    reset_btn = ft.Button(
        get_string("vault_reset"),
        icon=ft.Icons.WARNING_AMBER,
        style=ERROR_STYLE,
        on_click=on_reset,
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
                    get_string("vault_title"),
                    size=19,
                    font_family=FONT_BOLD,
                    color=COLORS["text_main"],
                ),
                ft.Text(
                    get_string("vault_cookies_note"),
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
                    change_section,
                    message,
                    ft.Container(height=4),
                    ft.Row(spacing=8, controls=[lock_btn, reset_btn]),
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

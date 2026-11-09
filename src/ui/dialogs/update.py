"""Update dialog: current version, manual check, download, install on restart.

The dialog talks to the UpdateService directly (the desktop UI never goes
through the REST API). Checks and downloads run on daemon threads; the
install step runs synchronously in the click handler — it is only a local
SHA-256 read plus launching the installer, so it never blocks on the
network. In dev/source mode install is an explicit no-op (the service
says so); the dialog never pretends an install happened.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable

import flet as ft

from ...core.strings import get_string
from ...services.update import UpdateError, UpdateService
from ..theme.colors import COLORS, FONT_BOLD, FONT_SEMIBOLD
from ..theme.styles import (
    ACCENT_STYLE,
    DIALOG_ACTIONS_PADDING,
    DIALOG_CONTENT_PADDING,
    DIALOG_SHAPE,
    DIALOG_TITLE_PADDING,
    status_card,
)


def _row(label: str, value: str) -> ft.Row:
    return ft.Row(
        spacing=8,
        controls=[
            ft.Text(label, size=13.5, color=COLORS["text_dim"], expand=True),
            ft.Text(
                value,
                size=13.5,
                font_family=FONT_SEMIBOLD,
                color=COLORS["text_main"],
            ),
        ],
    )


def _status_text(status: dict) -> str:
    """One honest line for the update state ("" when nothing is known yet)."""
    state = status.get("state") or "idle"
    current = status.get("current_version") or "?"
    available = status.get("available_version")
    if state == "checking":
        return get_string("update_checking")
    if state == "up_to_date":
        return get_string("update_up_to_date", version=current)
    if state == "available" and available:
        return get_string("update_available", version=available)
    if state == "downloading":
        return get_string("update_downloading")
    if state == "staged" and status.get("staged_version"):
        return get_string("update_staged", version=status["staged_version"])
    if state == "offline":
        return get_string("update_offline", version=current)
    if state == "error":
        return get_string("update_error", error=status.get("error") or "?")
    return ""


def open_update_dialog(
    page: ft.Page,
    update_service: UpdateService,
    on_changed: Callable[[], None] | None = None,
) -> None:
    message = ft.Text("", size=12.5, color=COLORS["error"], visible=False)
    body = ft.Column(spacing=4, tight=True)

    def _refresh_ui() -> None:
        with contextlib.suppress(Exception):
            page.update()

    def render() -> None:
        status = update_service.status()
        rows: list[ft.Control] = [
            _row(
                get_string("update_current_version"),
                status.get("current_version") or "?",
            ),
        ]
        text = _status_text(status)
        if text:
            rows.append(ft.Text(text, size=13.5, color=COLORS["text_sub"]))
        body.controls = rows
        state = status.get("state")
        check_btn.disabled = state in ("checking", "downloading")
        download_btn.visible = state == "available"
        download_btn.disabled = state != "available"
        install_btn.visible = state == "staged"
        install_btn.disabled = state != "staged"
        message.visible = False
        _refresh_ui()

    def say(text: str, color: str) -> None:
        message.value = text
        message.color = color
        message.visible = True
        _refresh_ui()

    def _after_change() -> None:
        render()
        if on_changed is not None:
            on_changed()

    def _run_check() -> None:
        update_service.check()
        _after_change()

    def on_check(_: ft.ControlEvent) -> None:
        check_btn.disabled = True
        _refresh_ui()
        threading.Thread(target=_run_check, name="multifox-update-check", daemon=True).start()

    def _run_download() -> None:
        try:
            update_service.download()
        except UpdateError as exc:
            say(str(exc), COLORS["error"])
            render()
            return
        say(get_string("update_downloaded"), COLORS["success"])
        _after_change()

    def on_download(_: ft.ControlEvent) -> None:
        download_btn.disabled = True
        _refresh_ui()
        threading.Thread(target=_run_download, name="multifox-update-download", daemon=True).start()

    def on_install(_: ft.ControlEvent) -> None:
        # Local work only (re-hash the staged file + launch the installer);
        # no network, so running it in the click handler is fine.
        try:
            result = update_service.prepare_install()
        except UpdateError as exc:
            say(str(exc), COLORS["error"])
            return
        if not result.get("installed"):
            # Dev/source mode: explicit no-op, never a pretended install.
            say(result.get("message") or get_string("update_dev_noop"), COLORS["warning"])
            render()
            return
        say(get_string("update_installing"), COLORS["success"])
        _refresh_ui()
        # The installer is launched detached; quit now so it can replace
        # the files. If the window refuses to close, the user closes the
        # app by hand — the installer is already running.
        with contextlib.suppress(Exception):
            page.window.close()

    check_btn = ft.Button(
        get_string("update_check"),
        icon=ft.Icons.SYSTEM_UPDATE,
        style=ACCENT_STYLE,
        on_click=on_check,
    )
    download_btn = ft.Button(
        get_string("update_download"),
        icon=ft.Icons.DOWNLOAD_OUTLINED,
        style=ACCENT_STYLE,
        visible=False,
        on_click=on_download,
    )
    install_btn = ft.Button(
        get_string("update_install_restart"),
        icon=ft.Icons.RESTART_ALT,
        style=ACCENT_STYLE,
        visible=False,
        on_click=on_install,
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
                    get_string("update_title"),
                    size=19,
                    font_family=FONT_BOLD,
                    color=COLORS["text_main"],
                ),
            ],
        ),
        content=ft.Container(
            width=460,
            content=ft.Column(
                spacing=8,
                tight=True,
                controls=[
                    status_card(body),
                    message,
                    ft.Row(
                        spacing=8,
                        controls=[check_btn, download_btn, install_btn],
                    ),
                    ft.Text(
                        get_string("update_dev_noop")
                        if not update_service.status().get("packaged")
                        else "",
                        size=12,
                        color=COLORS["text_dim"],
                        visible=not update_service.status().get("packaged"),
                    ),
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

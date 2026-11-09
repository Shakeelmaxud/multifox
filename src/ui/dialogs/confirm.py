from collections.abc import Callable

import flet as ft

from ...core.strings import get_string
from ..theme.colors import COLORS
from ..theme.styles import (
    DIALOG_ACTIONS_PADDING,
    DIALOG_CONTENT_PADDING,
    DIALOG_SHAPE,
    DIALOG_TITLE_PADDING,
    ERROR_STYLE,
)


def open_confirm_dialog(
    page: ft.Page,
    profile_name: str,
    on_confirm: Callable[[], None],
    *,
    title: str | None = None,
    body: str | None = None,
    action_label: str | None = None,
    action_icon: ft.IconData = ft.Icons.DELETE,
) -> None:

    def _on_confirm(_: ft.ControlEvent) -> None:
        on_confirm()
        page.pop_dialog()

    dlg = ft.AlertDialog(
        modal=True,
        bgcolor=COLORS["card_bg"],
        shape=DIALOG_SHAPE,
        title_padding=DIALOG_TITLE_PADDING,
        content_padding=DIALOG_CONTENT_PADDING,
        actions_padding=DIALOG_ACTIONS_PADDING,
        title=ft.Text(
            title if title is not None else get_string("confirm_delete_msg", name=profile_name),
            size=18,
            weight=ft.FontWeight.BOLD,
            color=COLORS["text_main"],
        ),
        content=ft.Text(
            body if body is not None else get_string("cannot_undo"),
            size=13,
            color=COLORS["text_sub"],
        ),
        actions=[
            ft.TextButton(get_string("cancel"), on_click=lambda _: page.pop_dialog()),
            ft.Button(
                action_label if action_label is not None else get_string("delete"),
                icon=action_icon,
                style=ERROR_STYLE,
                on_click=_on_confirm,
            ),
        ],
    )
    page.show_dialog(dlg)

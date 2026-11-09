"""Shared control styles for the dark design system.

One radius (10px) for every button/input, one accent for every primary
action, one focus treatment (accent border). Disabled states drop to a
muted fill instead of going transparent, so a disabled primary action
still reads as a control. Destructive actions use ERROR_STYLE; Stop
uses INK_STYLE (raised neutral), never red.
"""

from typing import Any

import flet as ft

from .colors import COLORS, FONT_MEDIUM, FONT_SEMIBOLD, RADII

CONTROL_RADIUS = RADII["control"]
_SHAPE = ft.RoundedRectangleBorder(radius=CONTROL_RADIUS)
_LABEL = ft.TextStyle(font_family=FONT_SEMIBOLD, size=14)
_PAD = ft.Padding.symmetric(horizontal=12)

# Dialog chrome shared by every AlertDialog (licence, vault, update,
# profile, features, confirm, cookies, export, MCP guide, log).
DIALOG_SHAPE = ft.RoundedRectangleBorder(radius=RADII["dialog"])
DIALOG_TITLE_PADDING = ft.Padding.only(left=24, right=24, top=22, bottom=0)
DIALOG_CONTENT_PADDING = ft.Padding.only(left=24, right=24, top=4, bottom=8)
DIALOG_ACTIONS_PADDING = ft.Padding.only(left=24, right=24, top=8, bottom=20)
# Soft lift for floating surfaces on the dark page.
DIALOG_SHADOW = ft.BoxShadow(
    blur_radius=48, spread_radius=0, color="rgba(0,0,0,0.55)", offset=ft.Offset(0, 16)
)
CARD_SHADOW = ft.BoxShadow(
    blur_radius=24, spread_radius=0, color="rgba(0,0,0,0.35)", offset=ft.Offset(0, 8)
)


def _state_bg(default: str, hovered: str, disabled: str | None = None) -> dict:
    states: dict = {
        ft.ControlState.DEFAULT: default,
        ft.ControlState.HOVERED: hovered,
        ft.ControlState.FOCUSED: hovered,
    }
    if disabled is not None:
        states[ft.ControlState.DISABLED] = disabled
    return states


ACCENT_STYLE = ft.ButtonStyle(
    shape=_SHAPE,
    bgcolor=_state_bg(COLORS["accent"], COLORS["accent_hover"], COLORS["rule_strong"]),
    color={
        ft.ControlState.DEFAULT: "#FFFFFF",
        ft.ControlState.DISABLED: COLORS["text_dim"],
    },
    text_style=_LABEL,
    padding=_PAD,
    elevation=0,
)

# Stop: raised neutral, not red; stopping is routine, not destructive.
INK_STYLE = ft.ButtonStyle(
    shape=_SHAPE,
    bgcolor=_state_bg(COLORS["ink_button"], "#39465A", COLORS["rule_strong"]),
    color={
        ft.ControlState.DEFAULT: COLORS["text_main"],
        ft.ControlState.DISABLED: COLORS["text_dim"],
    },
    text_style=_LABEL,
    padding=_PAD,
    elevation=0,
)

ERROR_STYLE = ft.ButtonStyle(
    shape=_SHAPE,
    bgcolor=_state_bg(COLORS["error"], COLORS["delete_hover"], COLORS["rule_strong"]),
    color={
        ft.ControlState.DEFAULT: "#FFFFFF",
        ft.ControlState.DISABLED: COLORS["text_dim"],
    },
    text_style=_LABEL,
    elevation=0,
)

OUTLINE_STYLE = ft.ButtonStyle(
    shape=_SHAPE,
    side=ft.BorderSide(1, COLORS["rule_strong"]),
    color=COLORS["text_main"],
    bgcolor={
        ft.ControlState.DEFAULT: COLORS["card_bg"],
        ft.ControlState.HOVERED: COLORS["surface_hover"],
    },
    overlay_color=COLORS["surface_hover"],
    text_style=ft.TextStyle(font_family=FONT_MEDIUM, size=13.5),
)

# Outline buttons sitting on the dark rail.
RAIL_STYLE = ft.ButtonStyle(
    shape=_SHAPE,
    side=ft.BorderSide(1, COLORS["cover_line"]),
    color=COLORS["cover_ink"],
    bgcolor={
        ft.ControlState.DEFAULT: "transparent",
        ft.ControlState.HOVERED: COLORS["cover_deep"],
    },
    overlay_color=COLORS["cover_deep"],
    text_style=ft.TextStyle(font_family=FONT_MEDIUM, size=13.5),
    padding=ft.Padding.symmetric(horizontal=10),
)

ICON_STYLE = ft.ButtonStyle(shape=_SHAPE, overlay_color=COLORS["surface_hover"])
DANGER_ICON_STYLE = ft.ButtonStyle(shape=_SHAPE, overlay_color=COLORS["error_tint"])

DLG_FIELD_KWARGS: dict[str, Any] = dict(
    border_radius=CONTROL_RADIUS,
    bgcolor=COLORS["input_bg"],
    color=COLORS["text_main"],
    border_color=COLORS["rule_strong"],
    focused_border_color=COLORS["accent"],
    label_style=ft.TextStyle(color=COLORS["text_sub"]),
    hint_style=ft.TextStyle(color=COLORS["text_dim"]),
    cursor_color=COLORS["accent"],
)


def status_card(content: ft.Control, *, tint: str | None = None) -> ft.Container:
    """A grouped-content card for dialog bodies (status rows, notices).

    Same padding/radius everywhere; `tint` overrides the fill for
    warning/error notice cards.
    """
    return ft.Container(
        padding=ft.Padding.symmetric(horizontal=14, vertical=12),
        border_radius=RADII["card"],
        bgcolor=tint or COLORS["surface_elevated"],
        border=ft.Border.all(1, COLORS["card_border"]),
        content=content,
    )

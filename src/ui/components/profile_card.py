from collections.abc import Callable

import flet as ft

from ...core.strings import get_string
from ...models.profile import Profile
from ...utils.proxy_parser import mask_proxy
from ..theme.colors import COLORS, FONT_DATA, FONT_SEMIBOLD, RADII
from ..theme.styles import DANGER_ICON_STYLE, ICON_STYLE
from .launch_button import build_launch_button

_OS_LABELS = {"windows": "WIN", "macos": "MAC", "linux": "LIN"}

# One column grid for the header and every row: (expand, fixed width).
COLUMNS = {
    "select": (None, 32),
    # Sized from real data: "shop-facebook-01", "1920x1080 · 12 CPU",
    # "198.51.100.40:1080", "America/Los_Angeles".
    "name": (9, None),
    "device": (11, None),
    "proxy": (9, None),
    "geo": (9, None),
    "status": (None, 100),
    # Launch button (112) + gap (8) + three 40px icon buttons + the "more" menu (36).
    "actions": (None, 284),
}
ROW_HEIGHT = 58


def _cell(key: str, content: ft.Control | None) -> ft.Container:
    expand, width = COLUMNS[key]
    return ft.Container(content=content, expand=expand, width=width)


def build_header_row(
    all_selected: bool, any_selected: bool, on_select_all: Callable[[bool], None]
) -> ft.Container:
    def label(key: str) -> ft.Text:
        return ft.Text(
            get_string(key), size=12, font_family=FONT_SEMIBOLD, color=COLORS["text_dim"]
        )

    box = ft.Checkbox(
        value=all_selected,
        tooltip=get_string("deselect_page") if all_selected else get_string("select_page"),
        on_change=lambda e: on_select_all(not all_selected),
    )
    return ft.Container(
        height=40,
        padding=ft.Padding.symmetric(horizontal=14),
        bgcolor=COLORS["paper_sunk"],
        border=ft.Border.only(bottom=ft.BorderSide(1, COLORS["card_border"])),
        content=ft.Row(
            spacing=12,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                _cell("select", box),
                _cell("name", label("col_profile")),
                _cell("device", label("col_device")),
                _cell("proxy", label("col_proxy")),
                _cell("geo", label("col_geo")),
                _cell("status", label("col_status")),
                _cell("actions", None),
            ],
        ),
    )


def build_profile_card(
    profile: Profile,
    is_loading: bool,
    is_running: bool,
    on_launch: Callable[[str], None],
    on_edit: Callable[[str], None],
    on_delete: Callable[[str], None],
    is_selected: bool = False,
    on_select: Callable[[str], None] | None = None,
    on_cookies: Callable[[str], None] | None = None,
    device: str = "",
    since: str = "",
    failed: bool = False,
    warmup_status: dict | None = None,
    on_warmup: Callable[[str], None] | None = None,
    on_warmup_stop: Callable[[str], None] | None = None,
    on_leak_test: Callable[[str], None] | None = None,
    on_extensions: Callable[[str], None] | None = None,
    on_tag: Callable[[str], None] | None = None,
) -> ft.Container:
    """One profile as a table row: identity, device, proxy, geo, stamp, actions."""
    if is_running:
        bg = COLORS["card_hover"]
    elif is_selected:
        bg = COLORS["card_selected_bg"]
    else:
        bg = COLORS["card_bg"]

    return ft.Container(
        height=ROW_HEIGHT,
        padding=ft.Padding.symmetric(horizontal=14),
        bgcolor=bg,
        border=ft.Border.only(
            bottom=ft.BorderSide(1, COLORS["card_border"]),
            left=ft.BorderSide(3, COLORS["accent"] if is_selected else bg),
        ),
        content=ft.Row(
            spacing=12,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                _cell(
                    "select",
                    ft.Checkbox(
                        value=is_selected,
                        tooltip=get_string("tooltip_select"),
                        on_change=lambda _, n=profile.name: on_select(n) if on_select else None,
                    ),
                ),
                _cell("name", _name(profile, warmup_status, on_tag)),
                _cell("device", _device(profile, device)),
                _cell("proxy", _proxy(profile)),
                _cell("geo", _geo(profile)),
                # A Row lets the stamp keep its own width instead of filling the cell.
                _cell("status", ft.Row(controls=[_stamp(is_loading, is_running, since, failed)])),
                _cell(
                    "actions",
                    ft.Row(
                        spacing=0,
                        alignment=ft.MainAxisAlignment.END,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            build_launch_button(profile.name, is_loading, is_running, on_launch),
                            ft.Container(width=8),
                            *_action_buttons(
                                profile.name, is_running, on_edit, on_delete, on_cookies
                            ),
                            _more_menu(
                                profile.name,
                                is_running,
                                warmup_status,
                                on_warmup,
                                on_warmup_stop,
                                on_leak_test,
                                on_extensions,
                            ),
                        ],
                    ),
                ),
            ],
        ),
    )


def _data(text: str, size: float = 12.5, color: str | None = None) -> ft.Text:
    return ft.Text(
        text,
        size=size,
        font_family=FONT_DATA,
        color=color or COLORS["text_main"],
        no_wrap=True,
        overflow=ft.TextOverflow.ELLIPSIS,
    )


def _minor(text: str, data: bool = False) -> ft.Text:
    return ft.Text(
        text,
        size=11.5,
        font_family=FONT_DATA if data else None,
        color=COLORS["text_dim"],
        no_wrap=True,
        overflow=ft.TextOverflow.ELLIPSIS,
    )


def _stack(*lines: ft.Control) -> ft.Column:
    return ft.Column(spacing=1, alignment=ft.MainAxisAlignment.CENTER, controls=list(lines))


def _tag_chip(tag: str, on_tag: Callable[[str], None] | None) -> ft.Container:
    """One tag chip on the profile row; clicking it filters by that tag."""
    return ft.Container(
        height=20,
        padding=ft.Padding.symmetric(horizontal=7),
        border_radius=RADII["chip"],
        bgcolor=COLORS["chip_bg"],
        border=ft.Border.all(1, COLORS["rule_strong"]),
        alignment=ft.Alignment(0, 0),
        tooltip=get_string("profile_filter_by_tag") if on_tag else None,
        ink=bool(on_tag),
        on_click=(lambda _, t=tag: on_tag(t)) if on_tag else None,
        content=ft.Text(tag, size=11, weight=ft.FontWeight.W_600, color=COLORS["text_sub"]),
    )


def _name(
    profile: Profile,
    warmup_status: dict | None,
    on_tag: Callable[[str], None] | None,
) -> ft.Column:
    """Name + tag chips on the first line; warm-up progress, else the notes,
    on the second — every row keeps two lines."""
    tooltip = profile.name
    if profile.notes:
        tooltip += "\n" + profile.notes
    chips = [_tag_chip(t, on_tag) for t in profile.tags[:2]]
    if len(profile.tags) > 2:
        chips.append(_tag_chip(f"+{len(profile.tags) - 2}", None))
    if warmup_status and warmup_status.get("state") == "running":
        minor_text = get_string(
            "warmup_running",
            done=warmup_status.get("sites_done", 0),
            total=warmup_status.get("sites_total", 0),
        )
        if warmup_status.get("current_site"):
            minor_text += f" · {warmup_status['current_site']}"
        minor = _minor(minor_text, data=True)
    elif profile.notes:
        first = profile.notes.splitlines()[0] if profile.notes.splitlines() else ""
        minor = _minor(first[:60])
    else:
        minor = _minor("")
    return _stack(
        ft.Row(
            spacing=6,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Text(
                    profile.name,
                    size=14,
                    font_family=FONT_SEMIBOLD,
                    color=COLORS["text_main"],
                    no_wrap=True,
                    overflow=ft.TextOverflow.ELLIPSIS,
                    tooltip=tooltip,
                    expand=True,
                ),
                *chips,
            ],
        ),
        minor,
    )


def _more_menu(
    name: str,
    is_running: bool,
    warmup_status: dict | None,
    on_warmup: Callable[[str], None] | None,
    on_warmup_stop: Callable[[str], None] | None,
    on_leak_test: Callable[[str], None] | None,
    on_extensions: Callable[[str], None] | None,
) -> ft.PopupMenuButton:
    """The per-profile "more" menu: warm-up, leak test, extensions."""
    warming_up = bool(warmup_status and warmup_status.get("state") == "running")
    return ft.PopupMenuButton(
        icon=ft.Icons.MORE_VERT,
        icon_size=19,
        icon_color=COLORS["text_sub"],
        tooltip=get_string("more_actions"),
        style=ICON_STYLE,
        items=[
            ft.PopupMenuItem(
                content=get_string("warmup_stop" if warming_up else "warmup_start"),
                icon=ft.Icons.STOP_ROUNDED if warming_up else ft.Icons.AUTORenew,
                on_click=lambda _, n=name: (
                    (on_warmup_stop(n) if warming_up else on_warmup(n))
                    if (on_warmup_stop if warming_up else on_warmup)
                    else None
                ),
            ),
            ft.PopupMenuItem(
                content=get_string("leak_test"),
                icon=ft.Icons.SHIELD_OUTLINED,
                tooltip=get_string("leak_test_tooltip"),
                disabled=not is_running,
                on_click=lambda _, n=name: on_leak_test(n) if on_leak_test else None,
            ),
            ft.PopupMenuItem(
                content=get_string("ext_title"),
                icon=ft.Icons.EXTENSION,
                on_click=lambda _, n=name: on_extensions(n) if on_extensions else None,
            ),
        ],
    )


def _device(profile: Profile, device: str) -> ft.Row:
    chrome = profile.engine == "chrome"
    engine = ft.Text(
        "Chrome" if chrome else "Camoufox",
        size=13,
        font_family=FONT_SEMIBOLD if chrome else None,
        color=COLORS["chrome"] if chrome else COLORS["text_main"],
    )
    return ft.Row(
        spacing=8,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        controls=[
            ft.Container(
                width=38,
                height=22,
                border_radius=RADII["chip"],
                bgcolor=COLORS["chip_bg"],
                border=ft.Border.all(1, COLORS["rule_strong"]),
                alignment=ft.Alignment(0, 0),
                tooltip=profile.os_type,
                content=ft.Text(
                    _OS_LABELS.get(profile.os_type, "OS"),
                    size=11,
                    font_family=FONT_DATA,
                    weight=ft.FontWeight.W_600,
                    color=COLORS["text_main"],
                ),
            ),
            ft.Container(
                expand=True,
                # Every row keeps two lines, so heights and baselines match.
                content=_stack(
                    engine,
                    _minor(device, data=True)
                    if device
                    else _minor(get_string("no_fingerprint_short")),
                ),
            ),
        ],
    )


def _proxy(profile: Profile) -> ft.Control:
    server = mask_proxy(profile.proxy)
    if not server:
        return _stack(
            ft.Text(get_string("direct_short"), size=13, color=COLORS["text_sub"]),
            _minor(get_string("no_proxy_short")),
        )
    scheme, _, rest = server.partition("://")
    return _stack(_data(rest), _minor(scheme.upper()))


def _geo(profile: Profile) -> ft.Column:
    follow = get_string("follows_ip")
    tz = (
        _data(profile.timezone)
        if profile.timezone
        else ft.Text(follow, size=13, color=COLORS["text_dim"])
    )
    locale = _minor(profile.locale, data=True) if profile.locale else _minor(follow)
    return _stack(tz, locale)


def _stamp(is_loading: bool, is_running: bool, since: str, failed: bool = False) -> ft.Control:
    """The entry stamp: a rotated rubber-stamp mark while a profile is live.

    State reads by form as well as ink: live is a double rule, starting a single
    thin rule set straight, failure a struck single rule in red.
    """
    if failed and not is_loading and not is_running:
        # Same footprint as the live stamp so the state that needs action is not
        # the smallest one on screen; a thin strike keeps the letters legible.
        return ft.Container(
            rotate=ft.Rotate(-0.07),
            width=86,
            padding=ft.Padding.symmetric(horizontal=9, vertical=5),
            border_radius=6,
            border=ft.Border.all(1.5, COLORS["error"]),
            tooltip=get_string("stamp_failed"),
            content=ft.Text(
                get_string("stamp_failed").upper(),
                size=10.5,
                text_align=ft.TextAlign.CENTER,
                font_family=FONT_DATA,
                weight=ft.FontWeight.W_700,
                color=COLORS["error"],
                style=ft.TextStyle(
                    decoration=ft.TextDecoration.LINE_THROUGH, decoration_thickness=0.8
                ),
            ),
        )
    if is_loading:
        return ft.Container(
            padding=ft.Padding.symmetric(horizontal=9, vertical=3),
            border_radius=6,
            border=ft.Border.all(1, COLORS["text_sub"]),
            content=ft.Text(
                get_string("stamp_starting").upper(),
                size=10.5,
                font_family=FONT_DATA,
                weight=ft.FontWeight.W_700,
                color=COLORS["text_sub"],
            ),
        )
    if not is_running:
        return ft.Text(get_string("stamp_idle"), size=13, color=COLORS["text_dim"])
    ink = COLORS["live"]
    lines: list[ft.Control] = [
        ft.Text(
            get_string("stamp_live").upper(),
            size=10.5,
            font_family=FONT_DATA,
            weight=ft.FontWeight.W_700,
            color=ink,
        )
    ]
    if since:
        lines.append(ft.Text(since, size=10, font_family=FONT_DATA, color=ink))
    # Double rule: an outer ring around the inked frame.
    return ft.Container(
        rotate=ft.Rotate(-0.07),
        padding=2,
        border_radius=8,
        border=ft.Border.all(1, ink),
        content=ft.Container(
            padding=ft.Padding.symmetric(horizontal=9, vertical=2),
            border_radius=6,
            border=ft.Border.all(1.5, ink),
            bgcolor=ft.Colors.with_opacity(0.12, COLORS["live"]),
            content=ft.Column(
                spacing=0,
                tight=True,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=lines,
            ),
        ),
    )


def _action_buttons(
    name: str,
    is_running: bool,
    on_edit: Callable[[str], None],
    on_delete: Callable[[str], None],
    on_cookies: Callable[[str], None] | None,
) -> list[ft.IconButton]:
    buttons = []
    if on_cookies:
        buttons.append(
            ft.IconButton(
                icon=ft.Icons.COOKIE_OUTLINED,
                icon_size=19,
                icon_color=COLORS["rule_strong"] if is_running else COLORS["text_sub"],
                tooltip=get_string("tooltip_cookies"),
                disabled=is_running,
                style=ICON_STYLE,
                on_click=lambda _, n=name: on_cookies(n),
            ),
        )
    return [
        *buttons,
        ft.IconButton(
            icon=ft.Icons.EDIT_OUTLINED,
            icon_size=19,
            icon_color=COLORS["text_sub"],
            tooltip=get_string("tooltip_edit"),
            style=ICON_STYLE,
            on_click=lambda _, n=name: on_edit(n),
        ),
        ft.IconButton(
            icon=ft.Icons.DELETE_OUTLINE,
            icon_size=19,
            icon_color=COLORS["rule_strong"] if is_running else COLORS["text_sub"],
            tooltip=get_string("tooltip_delete"),
            disabled=is_running,
            style=DANGER_ICON_STYLE,
            on_click=lambda _, n=name: on_delete(n),
        ),
    ]

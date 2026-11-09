"""Feature dialogs: warm-up, leak test, extensions, synchronizer, RPA.

Every dialog talks to the services directly (the desktop UI never goes
through the REST API), mirroring the web panel's modals with the same
vocabulary. Long work runs on daemon threads; UI updates from those
threads follow the same guarded ``page.update()`` pattern as the profile
dialog.
"""

from __future__ import annotations

import base64
import contextlib
import pathlib
import tempfile
import threading
import time
from collections.abc import Callable

import flet as ft

from ...core.strings import get_string
from ...models.profile import Profile
from ...services.automation.runner import TemplateRunner
from ...services.automation.templates import (
    STEP_TYPES,
    TemplateStore,
    TemplateValidationError,
    validate_step,
)
from ...services.browser.extensions import (
    ExtensionError,
    install_extension,
    list_extensions,
    remove_extension,
    resolve_profile_dir,
    set_enabled,
)
from ...services.browser.leaktest import LeakTestError, LeakTestService, list_sites
from ...services.browser.preloaded import (
    PreloadedError,
    install_preloaded,
    list_preloaded,
)
from ...services.browser.synchronizer import SyncError, get_sync_manager
from ...services.browser.warmup import (
    WarmupAlreadyRunningError,
    WarmupConfig,
    WarmupService,
)
from ..dialogs.confirm import open_confirm_dialog
from ..theme.colors import COLORS, FONT_BOLD, FONT_DATA, FONT_SEMIBOLD
from ..theme.styles import (
    ACCENT_STYLE,
    DIALOG_ACTIONS_PADDING,
    DIALOG_CONTENT_PADDING,
    DIALOG_SHAPE,
    DIALOG_TITLE_PADDING,
    DLG_FIELD_KWARGS,
    INK_STYLE,
    OUTLINE_STYLE,
)

_DATA = ft.TextStyle(font_family=FONT_DATA, size=13)


def _field(label: str, control: ft.Control, hint: str | None = None) -> ft.Column:
    return ft.Column(
        spacing=6,
        tight=True,
        horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        controls=[
            ft.Container(
                padding=ft.Padding.only(top=10),
                content=ft.Text(
                    label, size=12.5, font_family=FONT_SEMIBOLD, color=COLORS["text_sub"]
                ),
            ),
            control,
            *([ft.Text(hint, size=12, color=COLORS["text_dim"])] if hint else []),
        ],
    )


def _dialog(
    page: ft.Page,
    title: str,
    subtitle: str | None,
    content: ft.Control,
    actions: list[ft.Control],
    *,
    width: int = 460,
) -> ft.AlertDialog:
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
                ft.Text(title, size=19, font_family=FONT_BOLD, color=COLORS["text_main"]),
                *([ft.Text(subtitle, size=13.5, color=COLORS["text_sub"])] if subtitle else []),
            ],
        ),
        content=ft.Container(width=width, content=content),
        actions=actions,
    )
    page.show_dialog(dlg)
    return dlg


def _update(page: ft.Page) -> None:
    with contextlib.suppress(Exception):
        page.update()


# ---------------------------------------------------------------------------
# Warm-up
# ---------------------------------------------------------------------------


def _watch_warmup(warmup: WarmupService, name: str, log: Callable[[str], None]) -> None:
    """Poll a warm-up run and log how it ended (done / stopped / failed)."""

    def watch() -> None:
        while True:
            time.sleep(2)
            status = warmup.status(name)
            if status is None or status["state"] != "running":
                break
        if status is None:
            return
        state = status["state"]
        if state == "done":
            log(get_string("warmup_done", done=status["sites_done"]))
        elif state == "stopped":
            log(get_string("warmup_stopped"))
        elif state == "failed":
            log(get_string("warmup_failed", error=status.get("error") or "?"))

    threading.Thread(target=watch, daemon=True).start()


def open_warmup_dialog(
    page: ft.Page,
    profile: Profile,
    warmup: WarmupService,
    log: Callable[[str], None],
) -> None:
    sites_field = ft.TextField(value="12", keyboard_type=ft.KeyboardType.NUMBER, **DLG_FIELD_KWARGS)
    dwell_field = ft.TextField(value="20", keyboard_type=ft.KeyboardType.NUMBER, **DLG_FIELD_KWARGS)
    follow_box = ft.Checkbox(label=get_string("warmup_follow_links"), value=True)
    message = ft.Text("", size=12, color=COLORS["error"], visible=False)

    def on_start(_: ft.ControlEvent) -> None:
        try:
            max_sites = int((sites_field.value or "12").strip())
            dwell = float((dwell_field.value or "20").strip())
        except ValueError:
            message.value = get_string("error")
            message.visible = True
            _update(page)
            return
        if max_sites < 1 or dwell < 1:
            message.value = get_string("error")
            message.visible = True
            _update(page)
            return
        config = WarmupConfig(
            max_sites=max_sites,
            min_dwell_s=dwell,
            max_dwell_s=dwell,
            follow_link_chance=0.35 if follow_box.value else 0.0,
        )
        try:
            warmup.start(profile, config)
        except WarmupAlreadyRunningError:
            message.value = get_string("warmup_already_running")
            message.visible = True
            _update(page)
            return
        except ValueError as e:
            message.value = str(e)
            message.visible = True
            _update(page)
            return
        _watch_warmup(warmup, profile.name, log)
        page.pop_dialog()

    _dialog(
        page,
        get_string("warmup_start"),
        profile.name,
        ft.Column(
            tight=True,
            spacing=4,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            controls=[
                _field(get_string("warmup_sites"), sites_field),
                _field(get_string("warmup_duration"), dwell_field),
                follow_box,
                message,
            ],
        ),
        [
            ft.TextButton(
                get_string("cancel"),
                style=ft.ButtonStyle(color=COLORS["text_sub"]),
                on_click=lambda _: page.pop_dialog(),
            ),
            ft.Button(
                get_string("warmup_start"),
                icon=ft.Icons.PLAY_ARROW_ROUNDED,
                style=ACCENT_STYLE,
                on_click=on_start,
            ),
        ],
    )


def stop_warmup(warmup: WarmupService, name: str, log: Callable[[str], None]) -> None:
    status = warmup.stop(name)
    if status is None:
        log(get_string("warmup_no_run"))
    elif status["state"] == "stopped":
        log(get_string("warmup_stopped"))


# ---------------------------------------------------------------------------
# Leak test
# ---------------------------------------------------------------------------


def open_leaktest_dialog(
    page: ft.Page,
    profile_name: str,
    launcher,
    log: Callable[[str], None],
) -> None:
    sites = list_sites()
    site_dropdown = ft.Dropdown(
        options=[ft.DropdownOption(key=s["key"], text=s["name"]) for s in sites],
        value=sites[0]["key"] if sites else None,
        **DLG_FIELD_KWARGS,
    )
    message = ft.Text("", size=12, color=COLORS["error"], visible=False)
    run_btn = ft.Button(
        get_string("leak_test"),
        icon=ft.Icons.SHIELD_OUTLINED,
        style=ACCENT_STYLE,
    )

    def on_run(_: ft.ControlEvent) -> None:
        run_btn.disabled = True
        message.value = get_string("leak_test_running")
        message.color = COLORS["text_sub"]
        message.visible = True
        _update(page)
        site = site_dropdown.value or "pixelscan"

        def work() -> None:
            try:
                result = LeakTestService(launcher).run(profile_name, site=site)
            except LeakTestError as e:
                if e.status == 504:
                    text = get_string("leak_test_timeout")
                elif e.status == 409:
                    text = get_string("leak_test_not_running")
                else:
                    text = str(e)
                message.value = text
                message.color = COLORS["error"]
                run_btn.disabled = False
                _update(page)
                return
            except Exception as e:  # noqa: BLE001 - surface any failure honestly
                message.value = str(e)
                message.color = COLORS["error"]
                run_btn.disabled = False
                _update(page)
                return
            message.visible = False
            run_btn.disabled = False
            _update(page)
            page.pop_dialog()
            _show_leaktest_result(page, result)

        threading.Thread(target=work, daemon=True).start()

    run_btn.on_click = on_run
    _dialog(
        page,
        get_string("leak_test"),
        profile_name,
        ft.Column(
            tight=True,
            spacing=4,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            controls=[
                _field(get_string("leak_test_site"), site_dropdown),
                message,
                ft.Text(
                    get_string("leak_test_tooltip"),
                    size=12,
                    color=COLORS["text_dim"],
                ),
            ],
        ),
        [
            ft.TextButton(
                get_string("cancel"),
                style=ft.ButtonStyle(color=COLORS["text_sub"]),
                on_click=lambda _: page.pop_dialog(),
            ),
            run_btn,
        ],
    )


def _show_leaktest_result(page: ft.Page, result: dict) -> None:
    """The site's own report: signals verbatim, raw text, screenshot.

    Anything the site did not yield is shown as "Unreadable" with the
    reason — no score or verdict is ever invented here.
    """
    signals = result.get("signals") or {}
    rows: list[ft.Control] = []
    for spec in signals.values():
        value = spec.get("value") or ""
        if value == "unreadable":
            rows.append(
                ft.Column(
                    spacing=0,
                    tight=True,
                    controls=[
                        ft.Text(
                            f"{spec.get('label')}: {get_string('leak_test_unreadable')}",
                            size=13.5,
                            color=COLORS["text_main"],
                        ),
                        ft.Text(
                            spec.get("reason") or "",
                            size=12,
                            color=COLORS["text_dim"],
                        ),
                    ],
                )
            )
        else:
            rows.append(
                ft.Text(
                    f"{spec.get('label')}: {value}",
                    size=13.5,
                    color=COLORS["text_main"],
                    selectable=True,
                )
            )
    if not rows:
        rows.append(
            ft.Text(
                get_string("leak_test_unreadable"),
                size=13.5,
                color=COLORS["text_dim"],
            )
        )
    body: list[ft.Control] = [
        ft.Text(
            f"{result.get('site_name')} · {result.get('site_url')}",
            size=12.5,
            font_family=FONT_DATA,
            color=COLORS["text_sub"],
        ),
    ]
    if result.get("status") == "partial":
        body.append(
            ft.Container(
                margin=ft.Margin.only(top=8),
                padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                border_radius=8,
                bgcolor=COLORS["warn_tint"],
                content=ft.Text(
                    get_string("leak_test_partial"),
                    size=12.5,
                    color=COLORS["warn_text"],
                ),
            )
        )
    for warning in result.get("warnings") or []:
        body.append(ft.Text(warning, size=12, color=COLORS["warning"]))
    body.append(ft.Container(height=8))
    body.extend(rows)
    body.append(_field(get_string("leak_test_page_text"), _page_text(result.get("raw_text") or "")))
    shot_b64 = result.get("screenshot_png_base64")
    if shot_b64:
        try:
            png = base64.b64decode(shot_b64, validate=True)
            with tempfile.NamedTemporaryFile(
                suffix=".png", prefix="multifox-leaktest-", delete=False
            ) as tmp:
                tmp.write(png)
                shot_path = tmp.name
            body.append(
                _field(
                    get_string("leak_test_screenshot"),
                    ft.Image(
                        src=shot_path,
                        fit=ft.ImageFit.CONTAIN,
                        border_radius=8,
                        error_content=ft.Text(
                            get_string("leak_test_unreadable"),
                            size=12,
                            color=COLORS["text_dim"],
                        ),
                    ),
                )
            )
        except Exception:  # noqa: BLE001 - a bad screenshot never hides the text
            body.append(
                ft.Text(
                    get_string("leak_test_unreadable"),
                    size=12,
                    color=COLORS["text_dim"],
                )
            )
    elif result.get("screenshot_error"):
        body.append(
            ft.Text(
                str(result["screenshot_error"]),
                size=12,
                color=COLORS["text_dim"],
            )
        )
    _dialog(
        page,
        get_string("leak_test_result_title"),
        result.get("profile"),
        ft.Column(
            tight=False,
            spacing=4,
            scroll=ft.ScrollMode.AUTO,
            height=420,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            controls=body,
        ),
        [
            ft.TextButton(
                get_string("close_btn"),
                style=ft.ButtonStyle(color=COLORS["text_sub"]),
                on_click=lambda _: page.pop_dialog(),
            ),
        ],
        width=560,
    )


def _page_text(text: str) -> ft.Container:
    shown = text if len(text) <= 8000 else text[:8000] + "…"
    return ft.Container(
        padding=ft.Padding.all(10),
        border_radius=10,
        border=ft.Border.all(1, COLORS["card_border"]),
        bgcolor=COLORS["paper_sunk"],
        content=ft.Text(shown, size=12, font_family=FONT_DATA, selectable=True),
    )


# ---------------------------------------------------------------------------
# Extensions
# ---------------------------------------------------------------------------


def open_extensions_dialog(
    page: ft.Page,
    profile: Profile,
    launcher,
    file_picker: ft.FilePicker,
    log: Callable[[str], None],
) -> None:
    profile_dir = resolve_profile_dir(profile.name)
    running = launcher.is_running(profile.name)
    want_kind = "chrome" if profile.engine == "chrome" else "firefox"
    message = ft.Text("", size=12, color=COLORS["error"], visible=False)
    ext_list = ft.Column(spacing=4, tight=True)

    def say(text: str, color: str = COLORS["error"]) -> None:
        message.value = text
        message.color = color
        message.visible = True
        _update(page)

    def render_list() -> None:
        try:
            records = list_extensions(profile_dir)
        except ExtensionError as e:
            say(str(e))
            records = []
        if not records:
            ext_list.controls = [
                ft.Container(
                    alignment=ft.Alignment(0, 0),
                    padding=ft.Padding.symmetric(vertical=20, horizontal=12),
                    content=ft.Column(
                        tight=True,
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=8,
                        controls=[
                            ft.Icon(
                                ft.Icons.EXTENSION_OFF_OUTLINED,
                                size=36,
                                color=COLORS["text_dim"],
                            ),
                            ft.Text(
                                get_string("ext_empty"),
                                size=13.5,
                                color=COLORS["text_dim"],
                                text_align=ft.TextAlign.CENTER,
                            ),
                        ],
                    ),
                )
            ]
            _update(page)
            return
        rows: list[ft.Control] = []
        for record in records:
            enabled = record.enabled
            toggle = ft.TextButton(
                get_string("ext_disable" if enabled else "ext_enable"),
                disabled=running,
                on_click=lambda _, r=record: _toggle(r),
            )
            remove = ft.TextButton(
                get_string("ext_remove"),
                disabled=running,
                style=ft.ButtonStyle(color=COLORS["error"]),
                on_click=lambda _, r=record: _remove(r),
            )
            rows.append(
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                    border_radius=10,
                    border=ft.Border.all(1, COLORS["card_border"]),
                    bgcolor=COLORS["surface_elevated"],
                    content=ft.Row(
                        spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Column(
                                spacing=0,
                                tight=True,
                                expand=True,
                                controls=[
                                    ft.Text(
                                        f"{record.name} {record.version}",
                                        size=13.5,
                                        font_family=FONT_SEMIBOLD,
                                        color=COLORS["text_main"],
                                        no_wrap=True,
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                    ),
                                    ft.Text(
                                        (
                                            get_string("ext_enabled")
                                            if enabled
                                            else get_string("ext_disabled")
                                        )
                                        + " · "
                                        + (
                                            get_string("ext_signed")
                                            if record.signed
                                            else get_string("ext_unsigned")
                                        )
                                        + f" · {record.source_file}",
                                        size=12,
                                        color=COLORS["text_dim"],
                                        no_wrap=True,
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                    ),
                                ],
                            ),
                            toggle,
                            remove,
                        ],
                    ),
                )
            )
        ext_list.controls = rows
        _update(page)

    # --- Preloaded extensions (vetted bundle) -------------------------------
    # Entries come from src/assets/preloaded-extensions/preloaded.json via
    # list_preloaded(); each has its own opt-in (default: not installed).
    # An entry is "installed" when the profile's extension store holds a
    # record with the same (engine, name, version).
    preloaded_list = ft.Column(spacing=4, tight=True)

    def _installed_by_key() -> dict:
        try:
            records = list_extensions(profile_dir)
        except ExtensionError:
            return {}
        return {(r.engine, r.name, r.version): r for r in records}

    def _install_preloaded(entry) -> None:
        """Install one preloaded entry on a daemon thread (a
        download-on-demand entry fetches ~30 MB from the official store)."""
        say(f"{entry.name}…", COLORS["text_sub"])
        try:
            record = install_preloaded(profile_dir, entry.id, profile_engine=profile.engine)
        except PreloadedError as e:
            text = str(e)
            if "Could not download" in text:
                say(get_string("ext_download_failed") + ": " + text)
            else:
                say(text)
            return
        log(get_string("ext_installed", name=record.name, version=record.version))
        if launcher.is_running(profile.name):
            say(get_string("ext_preloaded_applies_next_launch"), COLORS["text_sub"])
        else:
            message.visible = False
        render_list()
        _render_preloaded()

    def _preloaded_row(entry, record) -> ft.Control:
        badge = get_string("ext_bundled" if entry.bundled else "ext_download_on_demand")
        details = ft.Column(
            spacing=0,
            tight=True,
            expand=True,
            controls=[
                ft.Text(
                    f"{entry.name} {entry.version}"
                    + (f" · {get_string('ext_preloaded_installed')}" if record else ""),
                    size=13.5,
                    font_family=FONT_SEMIBOLD,
                    color=COLORS["text_main"],
                    no_wrap=True,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
                ft.Text(
                    f"{badge} · {get_string('licence_title')}: {entry.licence}",
                    size=12,
                    color=COLORS["text_dim"],
                    no_wrap=True,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
                ft.Text(
                    entry.description,
                    size=12,
                    color=COLORS["text_dim"],
                ),
            ],
        )
        # Permissions are the extension's own declared list; hidden behind
        # a button so a long list doesn't drown the catalogue.
        perms_text = ft.Text(
            ", ".join(entry.permissions) if entry.permissions else "—",
            size=11.5,
            font_family=FONT_DATA,
            color=COLORS["text_sub"],
            visible=False,
        )

        def _toggle_perms(_: ft.ControlEvent) -> None:
            perms_text.visible = not perms_text.visible
            _update(page)

        perms_btn = ft.TextButton(
            get_string("ext_show_permissions"),
            on_click=_toggle_perms,
        )
        details.controls.append(perms_text)
        # The User-Agent Switcher is the one bundled entry that can fight
        # the profile fingerprint (PRELOADED.md); flag it by id prefix.
        warn = None
        if entry.id.startswith("user-agent-switcher"):
            warn = ft.Row(
                spacing=6,
                controls=[
                    ft.Icon(
                        ft.Icons.WARNING_AMBER_ROUNDED,
                        size=14,
                        color=COLORS["warning"],
                    ),
                    ft.Text(
                        get_string("ext_fingerprint_conflict"),
                        size=12,
                        color=COLORS["warn_text"],
                        expand=True,
                    ),
                ],
            )
        if record:
            action = ft.TextButton(
                get_string("ext_disable" if record.enabled else "ext_enable"),
                disabled=running,
                on_click=lambda _, r=record: _toggle(r),
            )
        elif entry.bundled or entry.fetchable:
            action = ft.Button(
                get_string("ext_preloaded_install"),
                style=ACCENT_STYLE,
                on_click=lambda _: threading.Thread(
                    target=_install_preloaded, args=(entry,), daemon=True
                ).start(),
            )
        else:
            # Store-link only: MultiFox cannot ship or fetch the file.
            action = ft.Column(
                spacing=4,
                tight=True,
                horizontal_alignment=ft.CrossAxisAlignment.END,
                controls=[
                    ft.Text(
                        get_string("ext_not_installable"),
                        size=12,
                        color=COLORS["text_dim"],
                    ),
                    ft.Button(
                        get_string("ext_install_from_store"),
                        style=OUTLINE_STYLE,
                        on_click=lambda _: page.launch_url(entry.source_url),
                    ),
                ],
            )
        return ft.Container(
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            border_radius=10,
            border=ft.Border.all(1, COLORS["success"] if record else COLORS["card_border"]),
            bgcolor=COLORS["surface_elevated"],
            content=ft.Column(
                spacing=6,
                controls=[
                    ft.Row(
                        spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[details, action],
                    ),
                    perms_btn,
                    *([warn] if warn else []),
                ],
            ),
        )

    def _render_preloaded() -> None:
        try:
            entries = list_preloaded()
        except PreloadedError as e:
            preloaded_list.controls = [ft.Text(str(e), size=13, color=COLORS["error"])]
            _update(page)
            return
        want_engine = "firefox" if profile.engine == "camoufox" else "chrome"
        installed = _installed_by_key()
        preloaded_list.controls = [
            _preloaded_row(entry, installed.get((entry.engine, entry.name, entry.version)))
            for entry in entries
            if entry.engine == want_engine
        ]
        _update(page)

    def _toggle(record) -> None:
        if launcher.is_running(profile.name):
            say(get_string("ext_running_note"))
            return
        try:
            set_enabled(profile_dir, record.id, not record.enabled)
        except ExtensionError as e:
            say(str(e))
            return
        render_list()
        _render_preloaded()

    def _remove(record) -> None:
        if launcher.is_running(profile.name):
            say(get_string("ext_running_note"))
            return

        def do_remove() -> None:
            try:
                remove_extension(profile_dir, record.id)
            except ExtensionError as e:
                say(str(e))
                return
            log(get_string("ext_removed", name=record.name))
            render_list()

        open_confirm_dialog(
            page,
            record.name,
            do_remove,
            title=get_string("ext_remove_confirm", name=record.name),
            body=get_string("ext_applies_next_launch"),
            action_label=get_string("ext_remove"),
        )

    async def _pick_file(_: ft.ControlEvent) -> None:
        files = await file_picker.pick_files(
            dialog_title=get_string("ext_install"),
            allowed_extensions=["crx", "xpi"],
        )
        if not files or not files[0].path:
            return
        path = pathlib.Path(files[0].path)
        try:
            data = path.read_bytes()
        except OSError as e:
            say(get_string("ext_install_failed", error=e))
            return
        try:
            record = install_extension(profile_dir, path.name, data, engine=profile.engine)
        except ExtensionError as e:
            text = str(e)
            if "needs an .xpi file" in text or "needs a .crx file" in text:
                say(get_string("ext_engine_mismatch", kind="." + want_kind))
            elif (
                "must be a .crx" in text
                or "must be a .xpi" in text
                or "not a valid" in text.lower()
            ):
                say(get_string("ext_invalid_file", kind="." + want_kind, error=text))
            else:
                say(get_string("ext_install_failed", error=text))
            return
        log(get_string("ext_installed", name=record.name, version=record.version))
        if launcher.is_running(profile.name):
            say(get_string("ext_applies_next_launch"), COLORS["text_sub"])
        else:
            message.visible = False
        render_list()
        _render_preloaded()

    render_list()
    _render_preloaded()
    _dialog(
        page,
        get_string("ext_title"),
        profile.name,
        ft.Column(
            tight=True,
            spacing=4,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            controls=[
                # The warning sits above the install button: it is read
                # BEFORE any file is chosen, never after.
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                    border_radius=8,
                    bgcolor=COLORS["warn_tint"],
                    content=ft.Row(
                        spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.START,
                        controls=[
                            ft.Icon(
                                ft.Icons.WARNING_AMBER_ROUNDED,
                                size=16,
                                color=COLORS["warning"],
                            ),
                            ft.Text(
                                get_string("ext_warning"),
                                size=12.5,
                                color=COLORS["warn_text"],
                                expand=True,
                            ),
                        ],
                    ),
                ),
                ft.Text(
                    get_string("ext_install_hint"),
                    size=12,
                    color=COLORS["text_dim"],
                ),
                ft.Row(
                    spacing=8,
                    controls=[
                        ft.Button(
                            get_string("ext_install"),
                            icon=ft.Icons.FILE_UPLOAD_OUTLINED,
                            style=ACCENT_STYLE,
                            on_click=_pick_file,
                        ),
                    ],
                ),
                message,
                ft.Container(height=4),
                ext_list,
                ft.Text(
                    get_string("ext_applies_next_launch"),
                    size=12,
                    color=COLORS["text_dim"],
                ),
                ft.Container(height=12),
                ft.Text(
                    get_string("ext_preloaded_title"),
                    size=14,
                    font_family=FONT_SEMIBOLD,
                    color=COLORS["text_main"],
                ),
                ft.Text(
                    get_string("ext_preloaded_disabled_default"),
                    size=12,
                    color=COLORS["text_dim"],
                ),
                preloaded_list,
            ],
        ),
        [
            ft.TextButton(
                get_string("close_btn"),
                style=ft.ButtonStyle(color=COLORS["text_sub"]),
                on_click=lambda _: page.pop_dialog(),
            ),
        ],
        width=560,
    )


# ---------------------------------------------------------------------------
# Synchronizer
# ---------------------------------------------------------------------------


def _busy_profiles() -> set[str]:
    """Profiles in an active sync session (source or target)."""
    busy: set[str] = set()
    for session in get_sync_manager().list_sessions():
        if session.active:
            busy.add(session.source)
            busy.update(session.targets)
    return busy


def open_sync_dialog(
    page: ft.Page,
    pm,
    launcher,
    log: Callable[[str], None],
) -> None:
    running_names = sorted(launcher.running_profile_names())
    session_id: list[str | None] = [None]
    alive = [True]
    status_text = ft.Text(get_string("sync_not_running"), size=13.5, color=COLORS["text_sub"])
    errors_text = ft.Text("", size=12, color=COLORS["error"], visible=False)
    message = ft.Text("", size=12, color=COLORS["error"], visible=False)
    source_dropdown = ft.Dropdown(
        options=[ft.DropdownOption(key=n, text=n) for n in running_names],
        value=running_names[0] if running_names else None,
        **DLG_FIELD_KWARGS,
    )
    target_boxes: dict[str, ft.Checkbox] = {}
    targets_column = ft.Column(spacing=2, tight=True)
    start_btn = ft.Button(
        get_string("sync_start"), icon=ft.Icons.PLAY_ARROW_ROUNDED, style=ACCENT_STYLE
    )
    stop_btn = ft.Button(
        get_string("sync_stop"), icon=ft.Icons.STOP_ROUNDED, style=INK_STYLE, disabled=True
    )

    def render_targets() -> None:
        source = source_dropdown.value
        busy = _busy_profiles()
        controls: list[ft.Control] = []
        for name in running_names:
            if name == source:
                continue
            box = ft.Checkbox(label=name, value=False, disabled=name in busy)
            target_boxes[name] = box
            controls.append(box)
        targets_column.controls = controls
        _refresh_start_state()

    def _refresh_start_state() -> None:
        picked = [n for n, b in target_boxes.items() if b.value]
        busy = _busy_profiles()
        source = source_dropdown.value
        start_btn.disabled = (
            session_id[0] is not None
            or not source
            or not picked
            or source in busy
            or any(n in busy for n in picked)
        )
        _update(page)

    def on_source_change(_: ft.ControlEvent) -> None:
        render_targets()

    source_dropdown.on_change = on_source_change

    def on_start(_: ft.ControlEvent) -> None:
        source = source_dropdown.value
        targets = [n for n, b in target_boxes.items() if b.value]
        if not source:
            message.value = get_string("sync_pick_source")
            message.visible = True
            _update(page)
            return
        if not targets:
            message.value = get_string("sync_need_targets")
            message.visible = True
            _update(page)
            return
        busy = _busy_profiles()
        for name in [source, *targets]:
            if name in busy:
                message.value = get_string("sync_profile_busy", name=name)
                message.visible = True
                _update(page)
                return
        try:
            session = get_sync_manager().start_session(source, targets, launcher)
        except SyncError as e:
            message.value = str(e)
            message.visible = True
            _update(page)
            return
        session_id[0] = session.id
        message.visible = False
        start_btn.disabled = True
        stop_btn.disabled = False
        log(get_string("sync_running", source=source, count=len(targets)))
        _update(page)

    def on_stop(_: ft.ControlEvent) -> None:
        if session_id[0] is None:
            return
        with contextlib.suppress(SyncError):
            get_sync_manager().stop_session(session_id[0])
        session_id[0] = None
        stop_btn.disabled = True
        log(get_string("sync_stopped"))
        _refresh_status(final=True)

    def _refresh_status(final: bool = False) -> None:
        if session_id[0] is None:
            status_text.value = get_string("sync_stopped" if final else "sync_not_running")
            errors_text.visible = False
            _refresh_start_state()
            _update(page)
            return
        try:
            status = get_sync_manager().get_session(session_id[0]).status()
        except SyncError:
            session_id[0] = None
            status_text.value = get_string("sync_stopped")
            stop_btn.disabled = True
            _update(page)
            return
        if not status["active"]:
            session_id[0] = None
            status_text.value = get_string("sync_stopped")
            errors_text.visible = False
            stop_btn.disabled = True
            _refresh_start_state()
            _update(page)
            return
        status_text.value = (
            get_string("sync_running", source=status["source"], count=len(status["targets"]))
            + " · "
            + get_string("sync_events_replayed", count=status["events_replayed"])
        )
        lines = []
        for target, errs in (status["errors"] or {}).items():
            for err in errs[-3:]:
                lines.append(get_string("sync_target_error", name=target, error=err))
        errors_text.value = "\n".join(lines)
        errors_text.visible = bool(lines)
        _update(page)

    def poll() -> None:
        while alive[0]:
            time.sleep(1)
            if not alive[0]:
                return
            try:
                _refresh_status()
            except Exception:  # noqa: BLE001 - a dead page ends the poller
                return

    start_btn.on_click = on_start
    stop_btn.on_click = on_stop
    render_targets()
    _dialog(
        page,
        get_string("sync_title"),
        None,
        ft.Column(
            tight=True,
            spacing=4,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            controls=[
                _field(get_string("sync_source"), source_dropdown, get_string("sync_pick_source")),
                ft.Text(
                    get_string("sync_targets"),
                    size=12.5,
                    font_family=FONT_SEMIBOLD,
                    color=COLORS["text_sub"],
                ),
                ft.Text(get_string("sync_pick_targets"), size=12, color=COLORS["text_dim"]),
                targets_column,
                message,
                ft.Row(spacing=8, controls=[start_btn, stop_btn]),
                ft.Container(height=4),
                status_text,
                errors_text,
            ],
        ),
        [
            ft.TextButton(
                get_string("close_btn"),
                style=ft.ButtonStyle(color=COLORS["text_sub"]),
                on_click=lambda _: (alive.__setitem__(0, False), page.pop_dialog()),
            ),
        ],
        width=520,
    )
    threading.Thread(target=poll, daemon=True).start()


# ---------------------------------------------------------------------------
# RPA (automation templates)
# ---------------------------------------------------------------------------

# Step type -> (param key, label, kind). Labels are industry terms, kept in
# English in both languages, like selector and URL elsewhere in the UI.
_STEP_PARAMS: dict[str, list[tuple[str, str, str]]] = {
    "navigate": [("url", "URL", "text")],
    "wait": [("seconds", "Seconds", "number")],
    "wait_for": [("selector", "Selector", "text")],
    "click": [("selector", "Selector", "text")],
    "type": [("selector", "Selector", "text"), ("text", "Text", "text")],
    "press": [("key", "Key", "text")],
    "scroll": [("pixels", "Pixels", "int")],
    "screenshot": [("full_page", "Full page", "bool")],
    "evaluate": [("script", "Script", "multiline")],
}


def _step_summary(step: dict) -> str:
    parts = [step.get("type", "?")]
    for key, _label, _kind in _STEP_PARAMS.get(step.get("type", ""), []):
        value = step.get(key)
        if value is None or value == "":
            continue
        text = str(value)
        if len(text) > 40:
            text = text[:40] + "…"
        parts.append(f"{key}={text}")
    return " · ".join(parts)


def open_rpa_dialog(
    page: ft.Page,
    launcher,
    log: Callable[[str], None],
) -> None:
    store = TemplateStore()
    running_names = sorted(launcher.running_profile_names())
    profile_dropdown = ft.Dropdown(
        options=[ft.DropdownOption(key=n, text=n) for n in running_names],
        value=running_names[0] if running_names else None,
        **DLG_FIELD_KWARGS,
    )
    message = ft.Text("", size=12, color=COLORS["error"], visible=False)
    status_text = ft.Text("", size=12.5, color=COLORS["text_sub"], visible=False)
    template_list = ft.Column(spacing=4, tight=True)
    running_flag = [False]

    def say(text: str, color: str = COLORS["error"]) -> None:
        message.value = text
        message.color = color
        message.visible = True
        _update(page)

    def render_templates() -> None:
        templates = store.list_templates()
        if not templates:
            template_list.controls = [
                ft.Container(
                    alignment=ft.Alignment(0, 0),
                    padding=ft.Padding.symmetric(vertical=20, horizontal=12),
                    content=ft.Column(
                        tight=True,
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=8,
                        controls=[
                            ft.Icon(
                                ft.Icons.AUTO_AWESOME_OUTLINED,
                                size=36,
                                color=COLORS["text_dim"],
                            ),
                            ft.Text(
                                get_string("rpa_no_templates"),
                                size=13.5,
                                color=COLORS["text_dim"],
                                text_align=ft.TextAlign.CENTER,
                            ),
                        ],
                    ),
                )
            ]
            _update(page)
            return
        rows: list[ft.Control] = []
        for template in templates:
            name = template["name"]
            builtin = template.get("builtin", False)
            run_btn = ft.TextButton(
                get_string("rpa_run"),
                disabled=running_flag[0],
                on_click=lambda _, n=name: _run(n),
            )
            delete_btn = (
                ft.TextButton(
                    get_string("rpa_delete_template"),
                    disabled=running_flag[0],
                    style=ft.ButtonStyle(color=COLORS["error"]),
                    on_click=lambda _, n=name: _delete(n),
                )
                if not builtin
                else ft.Container()
            )
            rows.append(
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                    border_radius=10,
                    border=ft.Border.all(1, COLORS["card_border"]),
                    bgcolor=COLORS["surface_elevated"],
                    content=ft.Row(
                        spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Column(
                                spacing=0,
                                tight=True,
                                expand=True,
                                controls=[
                                    ft.Row(
                                        spacing=6,
                                        controls=[
                                            ft.Text(
                                                name,
                                                size=13.5,
                                                font_family=FONT_SEMIBOLD,
                                                color=COLORS["text_main"],
                                                no_wrap=True,
                                                overflow=ft.TextOverflow.ELLIPSIS,
                                            ),
                                            *(
                                                [
                                                    ft.Container(
                                                        padding=ft.Padding.symmetric(
                                                            horizontal=6, vertical=1
                                                        ),
                                                        border_radius=6,
                                                        bgcolor=COLORS["chip_bg"],
                                                        border=ft.Border.all(
                                                            1, COLORS["rule_strong"]
                                                        ),
                                                        content=ft.Text(
                                                            get_string("rpa_builtin"),
                                                            size=11,
                                                            color=COLORS["text_sub"],
                                                        ),
                                                    )
                                                ]
                                                if builtin
                                                else []
                                            ),
                                        ],
                                    ),
                                    ft.Text(
                                        (template.get("description") or "")
                                        + f" · {template.get('steps', 0)} "
                                        + get_string("rpa_steps").lower(),
                                        size=12,
                                        color=COLORS["text_dim"],
                                        no_wrap=True,
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                    ),
                                ],
                            ),
                            run_btn,
                            delete_btn,
                        ],
                    ),
                )
            )
        template_list.controls = rows
        _update(page)

    def _delete(name: str) -> None:
        def do_delete() -> None:
            try:
                store.delete_template(name)
            except TemplateValidationError as e:
                say(str(e))
                return
            render_templates()

        open_confirm_dialog(
            page,
            name,
            do_delete,
            title=get_string("rpa_confirm_delete", name=name),
            action_label=get_string("rpa_delete_template"),
        )

    def _run(name: str) -> None:
        profile_name = profile_dropdown.value
        if not profile_name or not launcher.is_running(profile_name):
            say(get_string("rpa_profile_not_running"))
            return
        template = store.get_template(name)
        if template is None:
            say(get_string("error"))
            return
        running_flag[0] = True
        status_text.value = get_string("rpa_running")
        status_text.visible = True
        render_templates()
        _update(page)

        def work() -> None:
            try:
                run_log = TemplateRunner(launcher).run(template, profile_name)
            except Exception as e:  # noqa: BLE001 - a failed start is a failed run
                status_text.value = get_string("rpa_run_failed", index=0) + f": {e}"
                status_text.visible = True
                running_flag[0] = False
                render_templates()
                _update(page)
                return
            running_flag[0] = False
            if run_log["status"] == "completed":
                status_text.value = get_string("rpa_run_completed")
                log(get_string("rpa_run_completed") + f": {name} → {profile_name}")
            else:
                failed = next(
                    (s for s in run_log["steps"] if s["status"] == "failed"),
                    None,
                )
                index = failed["index"] if failed else 0
                status_text.value = get_string("rpa_run_failed", index=index)
            status_text.visible = True
            render_templates()
            _update(page)
            _show_run_log(page, run_log)

        threading.Thread(target=work, daemon=True).start()

    render_templates()
    _dialog(
        page,
        get_string("rpa_title"),
        get_string("rpa_templates"),
        ft.Column(
            tight=True,
            spacing=4,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            controls=[
                _field(get_string("col_profile"), profile_dropdown),
                ft.Row(
                    spacing=8,
                    controls=[
                        ft.Button(
                            get_string("rpa_new_template"),
                            icon=ft.Icons.ADD,
                            style=ACCENT_STYLE,
                            on_click=lambda _: _open_new_template_dialog(
                                page, store, render_templates
                            ),
                        ),
                    ],
                ),
                message,
                status_text,
                ft.Container(height=4),
                template_list,
            ],
        ),
        [
            ft.TextButton(
                get_string("close_btn"),
                style=ft.ButtonStyle(color=COLORS["text_sub"]),
                on_click=lambda _: page.pop_dialog(),
            ),
        ],
        width=560,
    )


def _show_run_log(page: ft.Page, run_log: dict) -> None:
    rows: list[ft.Control] = []
    for step in run_log.get("steps", []):
        status = step.get("status", "?")
        color = (
            COLORS["success"]
            if status == "ok"
            else COLORS["error"]
            if status == "failed"
            else COLORS["text_dim"]
        )
        lines = [
            ft.Text(
                f"#{step.get('index', '?')} {step.get('type', '?')} — {status} "
                f"({step.get('elapsed_ms', 0)} ms)",
                size=13,
                color=color,
            )
        ]
        if step.get("error"):
            lines.append(
                ft.Text(str(step["error"]), size=12, color=COLORS["error"], selectable=True)
            )
        result = step.get("result") or {}
        if isinstance(result, dict) and result.get("path"):
            lines.append(
                ft.Text(
                    get_string("rpa_screenshot_saved") + f": {result['path']}",
                    size=12,
                    color=COLORS["text_dim"],
                    selectable=True,
                )
            )
        rows.append(ft.Column(spacing=0, tight=True, controls=lines))
    title = (
        get_string("rpa_run_completed")
        if run_log.get("status") == "completed"
        else get_string(
            "rpa_run_failed",
            index=next(
                (s["index"] for s in run_log.get("steps", []) if s["status"] == "failed"),
                0,
            ),
        )
    )
    _dialog(
        page,
        get_string("rpa_run_log"),
        f"{run_log.get('template')} → {run_log.get('profile')} · {title}",
        ft.Column(
            tight=False,
            spacing=6,
            scroll=ft.ScrollMode.AUTO,
            height=320,
            controls=rows or [ft.Text(get_string("rpa_no_templates"), size=13)],
        ),
        [
            ft.TextButton(
                get_string("close_btn"),
                style=ft.ButtonStyle(color=COLORS["text_sub"]),
                on_click=lambda _: page.pop_dialog(),
            ),
        ],
        width=560,
    )


def _open_new_template_dialog(
    page: ft.Page,
    store: TemplateStore,
    on_saved: Callable[[], None],
) -> None:
    name_field = ft.TextField(**DLG_FIELD_KWARGS)
    desc_field = ft.TextField(**DLG_FIELD_KWARGS)
    steps: list[dict] = []
    steps_column = ft.Column(spacing=4, tight=True)
    message = ft.Text("", size=12, color=COLORS["error"], visible=False)
    param_fields: dict[str, ft.Control] = {}
    params_column = ft.Column(spacing=4, tight=True)
    type_dropdown = ft.Dropdown(
        options=[ft.DropdownOption(key=t, text=t) for t in STEP_TYPES],
        value=STEP_TYPES[0],
        **DLG_FIELD_KWARGS,
    )

    def render_params() -> None:
        step_type = type_dropdown.value or STEP_TYPES[0]
        param_fields.clear()
        controls: list[ft.Control] = []
        for key, label, kind in _STEP_PARAMS.get(step_type, []):
            if kind == "bool":
                box = ft.Checkbox(label=label, value=False)
                param_fields[key] = box
                controls.append(box)
            elif kind == "multiline":
                field = ft.TextField(multiline=True, min_lines=2, max_lines=4, **DLG_FIELD_KWARGS)
                param_fields[key] = field
                controls.append(_field(label, field))
            else:
                field = ft.TextField(
                    keyboard_type=(
                        ft.KeyboardType.NUMBER
                        if kind in ("number", "int")
                        else ft.KeyboardType.TEXT
                    ),
                    **DLG_FIELD_KWARGS,
                )
                param_fields[key] = field
                controls.append(_field(label, field))
        params_column.controls = controls
        _update(page)

    def render_steps() -> None:
        rows: list[ft.Control] = []
        for index, step in enumerate(steps):
            rows.append(
                ft.Row(
                    spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Text(
                            f"{index + 1}. {_step_summary(step)}",
                            size=13,
                            color=COLORS["text_main"],
                            expand=True,
                            no_wrap=True,
                            overflow=ft.TextOverflow.ELLIPSIS,
                        ),
                        ft.IconButton(
                            icon=ft.Icons.DELETE_OUTLINE,
                            icon_size=18,
                            icon_color=COLORS["text_sub"],
                            on_click=lambda _, i=index: (
                                steps.pop(i),
                                render_steps(),
                            ),
                        ),
                    ],
                )
            )
        steps_column.controls = rows
        _update(page)

    def on_add_step(_: ft.ControlEvent) -> None:
        step_type = type_dropdown.value or STEP_TYPES[0]
        step: dict = {"type": step_type}
        for key, _label, kind in _STEP_PARAMS.get(step_type, []):
            control = param_fields.get(key)
            if control is None:
                continue
            if kind == "bool":
                step[key] = bool(control.value)
            elif kind == "number":
                try:
                    step[key] = float((control.value or "").strip())
                except ValueError:
                    message.value = f"{key}: must be a number"
                    message.visible = True
                    _update(page)
                    return
            elif kind == "int":
                try:
                    step[key] = int((control.value or "").strip())
                except ValueError:
                    message.value = f"{key}: must be an integer"
                    message.visible = True
                    _update(page)
                    return
            else:
                step[key] = control.value or ""
        try:
            validate_step(step, len(steps))
        except TemplateValidationError as e:
            message.value = str(e)
            message.visible = True
            _update(page)
            return
        steps.append(step)
        message.visible = False
        render_steps()

    def on_save(_: ft.ControlEvent) -> None:
        name = (name_field.value or "").strip()
        try:
            store.save_template(
                {
                    "name": name,
                    "description": (desc_field.value or "").strip(),
                    "steps": steps,
                }
            )
        except TemplateValidationError as e:
            message.value = str(e)
            message.visible = True
            _update(page)
            return
        page.pop_dialog()
        on_saved()

    type_dropdown.on_change = lambda _: render_params()
    render_params()
    render_steps()
    _dialog(
        page,
        get_string("rpa_new_template"),
        None,
        ft.Column(
            tight=True,
            spacing=4,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            controls=[
                _field(get_string("rpa_template_name"), name_field),
                _field(get_string("rpa_template_description"), desc_field),
                _field(get_string("rpa_step_type"), type_dropdown),
                params_column,
                ft.Row(
                    spacing=8,
                    controls=[
                        ft.Button(
                            get_string("rpa_add_step"),
                            icon=ft.Icons.ADD,
                            style=OUTLINE_STYLE,
                            on_click=on_add_step,
                        ),
                    ],
                ),
                ft.Text(
                    get_string("rpa_steps"),
                    size=12.5,
                    font_family=FONT_SEMIBOLD,
                    color=COLORS["text_sub"],
                ),
                steps_column,
                message,
            ],
        ),
        [
            ft.TextButton(
                get_string("cancel"),
                style=ft.ButtonStyle(color=COLORS["text_sub"]),
                on_click=lambda _: page.pop_dialog(),
            ),
            ft.Button(
                get_string("save_changes"),
                icon=ft.Icons.SAVE,
                style=ACCENT_STYLE,
                on_click=on_save,
            ),
        ],
        width=560,
    )

import asyncio
import os
import time

import flet as ft

from ..core.config import DATA_DIR
from ..core.container import Container
from ..core.logging import get_logger
from ..core.strings import current_language, get_string, set_language
from ..interfaces.protocols import IBrowserLauncher, IProfileManager, IProxyService
from ..services.browser import fingerprint
from .components import (
    build_content_area,
    build_empty_state,
    build_profile_card,
    build_sidebar,
    build_ui_refs,
    rebuild_bulk_bar,
)
from .components.profile_card import build_header_row
from .components.sidebar import build_filter_buttons
from .dialogs.mcp_guide import open_mcp_guide
from .dialogs.vault import open_vault_lock_dialog
from .handlers import AppHandlers
from .refs import UIRefs
from .state import ITEMS_PER_PAGE, AppState
from .theme import COLORS, configure_page
from .theme.colors import FONT_SEMIBOLD
from .theme.page import ASSETS_DIR
from .theme.styles import ACCENT_STYLE

logger = get_logger("app")


class App:
    def __init__(self, container: Container | None = None) -> None:
        c = container or Container()
        self.pm: IProfileManager = c.profile_manager
        self.bl: IBrowserLauncher = c.browser_launcher
        self.ps: IProxyService = c.proxy_service
        self.warmup = c.warmup_service
        self.licence = c.licence_service
        self.update = c.update_service
        self.vault = c.vault_service
        self.state = AppState()
        self.page: ft.Page | None = None
        self._reconcile_started = False
        self.refs: UIRefs | None = None
        self.filter = "all"
        self._live_since: dict[str, str] = {}
        self._filter_column = ft.Column(spacing=2)
        self._header_slot = ft.Container()
        self._last_warmup_refresh = 0.0
        self._update_banner_dismissed = False
        self._last_update_state: str | None = None
        c.event_bus.subscribe(self.state.schedule_refresh)
        self.h = AppHandlers(
            pm=self.pm,
            bl=self.bl,
            ps=self.ps,
            state=self.state,
            get_page=lambda: self.page,
            get_refs=lambda: self.refs,
            log_fn=self._log,
            refresh_fn=self._refresh_profiles,
            get_page_profiles=self._get_page_profiles,
            warmup_service=self.warmup,
            licence_service=self.licence,
            update_service=self.update,
            vault_service=self.vault,
            rebuild_fn=self._build_ui,
        )

    def run(self) -> None:
        ft.run(self._main, assets_dir=ASSETS_DIR)

    def _main(self, page: ft.Page) -> None:
        self.page = page
        configure_page(page)
        fp = ft.FilePicker()
        page.services.append(fp)
        self.clipboard = ft.Clipboard()
        page.services.append(self.clipboard)
        self._file_picker = fp
        self._build_ui()
        # Vault gate: a locked vault (or a first run with no vault yet)
        # blocks the UI with the lock/setup dialog until the user unlocks,
        # creates a vault, or explicitly skips. Profile launches and edits
        # stay unusable while locked because the proxy credentials live
        # in the vault.
        if self.vault is not None and (self.vault.is_locked or not self.vault.exists):
            open_vault_lock_dialog(page, self.vault, self.pm, on_done=self._refresh_profiles)
        self.state._last_running_snapshot = self.bl.running_profile_names()
        if not self._reconcile_started:
            self._reconcile_started = True
            page.run_task(self._ui_reconcile_loop)
        # Background update check on launch (non-blocking daemon thread;
        # offline stays silent — see services/update/). The reconcile loop
        # picks up the state change and shows the banner.
        if self.update is not None:
            self.update.check_async()

    def _build_ui(self) -> None:
        """(Re)build every control; strings are read at build time."""
        assert self.page is not None
        self.refs = build_ui_refs(
            pm=self.pm,
            on_change_page=self._change_page,
            file_picker=self._file_picker,
            on_search=self._on_search,
        )
        self._filter_column = ft.Column(spacing=2)
        self._header_slot = ft.Container()
        self.page.title = get_string("window_title")
        self.page.controls.clear()
        self.page.add(self._build_root_layout(self.refs))
        self._restore_log()
        self._refresh_profiles()

    def _restore_log(self) -> None:
        """Refill a freshly built log pane (flush_log only returns new lines)."""
        r = self.refs
        assert r is not None
        lines = self.state.get_all_log_lines()[-6:]
        r.log_text.value = "\n".join(lines)
        r.log_column.height = max(72, len(lines) * 18 + 20)
        r.log_column.visible = bool(lines) and not self.state.log_collapsed
        r.log_toggle_btn.icon = (
            ft.Icons.KEYBOARD_ARROW_RIGHT
            if self.state.log_collapsed
            else ft.Icons.KEYBOARD_ARROW_DOWN
        )

    def _set_language(self, code: str) -> None:
        if code == current_language():
            return
        set_language(code)
        self.state.search_query = ""
        self.state.tag_filter = ""
        self._build_ui()

    def _build_root_layout(self, r: UIRefs) -> ft.Row:
        tier = self.licence.status().get("tier") if self.licence else "free"
        licence_label = (
            get_string("licence_title")
            + " · "
            + get_string("licence_active" if tier == "pro" else "licence_free")
        )
        update_label = get_string("update_title")
        if self.update is not None:
            ust = self.update.status()
            if ust.get("state") in ("available", "staged"):
                version = ust.get("available_version") or ust.get("staged_version") or "?"
                update_label = f"{get_string('update_title')} · v{version}"
        vault_label = get_string("vault_title")
        if self.vault is not None:
            if not self.vault.exists:
                vault_label += " · " + get_string("vault_not_setup")
            elif self.vault.is_locked:
                vault_label += " · " + get_string("vault_locked")
            else:
                vault_label += " · " + get_string("vault_unlocked")
        sidebar = build_sidebar(
            r.stats_text,
            r.running_text,
            r.log_text,
            r.log_column,
            r.log_toggle_btn,
            on_new_profile=lambda _: self.h.open_add_dialog(),
            on_import=self.h.on_import,
            on_export=lambda _: self.h.on_export_open(),
            on_mcp=lambda _: open_mcp_guide(self.page, self.clipboard),
            on_toggle_log=lambda _: self.h.toggle_log(),
            on_fullscreen_log=lambda _: self.h.open_log_fullscreen(),
            filter_column=self._filter_column,
            language=current_language(),
            on_language=self._set_language,
            on_sync=lambda _: self.h.on_sync(),
            on_cloud_sync=lambda _: self.h.on_cloud_sync(),
            on_rpa=lambda _: self.h.on_rpa(),
            on_licence=lambda _: self.h.on_licence(),
            licence_label=licence_label,
            on_vault=lambda _: self.h.on_vault(),
            vault_label=vault_label,
            on_update=lambda _: self.h.on_update(),
            update_label=update_label,
        )
        content = build_content_area(
            r.content_subtitle,
            r.profile_list_area,
            r.prev_btn,
            r.next_btn,
            r.page_label,
            r.bulk_bar,
            r.search_field,
            header_slot=self._header_slot,
        )
        return ft.Row(
            expand=True,
            spacing=0,
            controls=[
                sidebar,
                content,
            ],
        )

    def _update_header_slot(self) -> None:
        """The 'Update available' banner above the profile sheet.

        Shown only when a newer release is available or staged (and not
        dismissed); every other state — including offline — leaves the
        slot empty and silent.
        """
        if self.update is None:
            return
        status = self.update.status()
        state = status.get("state")
        if self._update_banner_dismissed or state not in ("available", "staged"):
            if self._header_slot.content is not None:
                self._header_slot.content = None
            return
        if state == "available":
            text = get_string("update_available", version=status.get("available_version") or "?")
        else:
            text = get_string("update_staged", version=status.get("staged_version") or "?")
        self._header_slot.content = ft.Container(
            margin=ft.Margin.only(bottom=10),
            padding=ft.Padding.symmetric(horizontal=12, vertical=10),
            border_radius=10,
            border=ft.Border.all(1, COLORS["warning"]),
            bgcolor=COLORS["warn_tint"],
            content=ft.Row(
                spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Icon(
                        ft.Icons.SYSTEM_UPDATE,
                        size=16,
                        color=COLORS["warning"],
                    ),
                    ft.Text(text, size=13, color=COLORS["warn_text"], expand=True),
                    ft.Button(
                        get_string("update_title"),
                        style=ACCENT_STYLE,
                        on_click=lambda _: self.h.on_update(),
                    ),
                    ft.TextButton(
                        get_string("update_dismiss"),
                        style=ft.ButtonStyle(color=COLORS["text_sub"]),
                        on_click=self._dismiss_update_banner,
                    ),
                ],
            ),
        )

    def _dismiss_update_banner(self, _: ft.ControlEvent) -> None:
        self._update_banner_dismissed = True
        self._header_slot.content = None
        self._safe_update()

    def _on_search(self, query: str) -> None:
        # Free-text search is a substring match; typing here clears an
        # exact tag-chip filter (on_tag) so the two never stack.
        self.state.tag_filter = ""
        self.state.search_query = query.strip().lower()
        self.state.current_page = 1
        self._refresh_profiles()

    def _on_filter(self, fid: str) -> None:
        self.filter = fid
        self.state.current_page = 1
        self._refresh_profiles()

    def _filter_tests(self) -> dict:
        return {
            "all": lambda p: True,
            "running": lambda p: self.bl.is_running(p.name),
            "proxy": lambda p: bool(p.proxy),
            "direct": lambda p: not p.proxy,
            "chrome": lambda p: p.engine == "chrome",
        }

    def _get_page_profiles(self) -> tuple[list, list, int]:
        # A tag-chip click filters by exact tag (ProfileManager.search
        # tag=, same as the API ?tag= filter); the search box matches
        # name, notes and tags by substring. Then the rail filter
        # applies on top.
        if self.state.tag_filter:
            all_profiles = self.pm.search(tag=self.state.tag_filter)
        elif q := self.state.search_query:
            all_profiles = self.pm.search(query=q)
        else:
            all_profiles = self.pm.list_profiles()
        test = self._filter_tests().get(self.filter, lambda p: True)
        all_profiles = [p for p in all_profiles if test(p)]
        total = max(1, (len(all_profiles) + ITEMS_PER_PAGE - 1) // ITEMS_PER_PAGE)
        self.state.current_page = min(self.state.current_page, total)
        start = (self.state.current_page - 1) * ITEMS_PER_PAGE
        return all_profiles, all_profiles[start : start + ITEMS_PER_PAGE], total

    def _refresh_profiles(self) -> None:
        r = self.refs
        assert r is not None
        self._update_stats()
        self._flush_log()
        self._update_header_slot()
        all_profiles, page_profiles, total_pages = self._get_page_profiles()
        # Live warm-up progress per profile (cheap dict lookup; a run that
        # just finished is still shown until its watcher logs the outcome).
        warmup_statuses = self.warmup.statuses() if self.warmup is not None else {}

        all_names = set(self.pm.profiles)
        for stale in self.state.selected_names() - all_names:
            self.state.toggle_selection(stale)

        running = self.bl.running_profile_names()
        # A failure mark lasts until the profile runs again or is gone.
        self.state.failed.intersection_update(all_names - running)
        for name in running - set(self._live_since):
            self._live_since[name] = time.strftime("%H:%M")
        for name in set(self._live_since) - running:
            del self._live_since[name]

        everything = self.pm.list_profiles()
        tests = self._filter_tests()
        self._filter_column.controls = build_filter_buttons(
            self.filter,
            {fid: sum(1 for p in everything if test(p)) for fid, test in tests.items()},
            self._on_filter,
        )
        names = [p.name for p in page_profiles]
        all_sel = bool(names) and all(self.state.is_selected(n) for n in names)
        any_sel = any(self.state.is_selected(n) for n in names)
        self._header_slot.content = (
            build_header_row(
                all_sel,
                any_sel,
                lambda select: self.h.on_select_all_page() if select else self.h.on_deselect_page(),
            )
            if page_profiles
            else None
        )

        r.profile_list_area.controls = (
            [
                build_profile_card(
                    p,
                    self.state.is_loading(p.name),
                    self.bl.is_running(p.name),
                    self.h.on_launch,
                    self.h.on_edit,
                    self.h.on_delete,
                    is_selected=self.state.is_selected(p.name),
                    on_select=self.h.on_toggle_select,
                    on_cookies=self.h.on_cookies,
                    device=self._device_label(p.name),
                    since=self._live_since.get(p.name, ""),
                    failed=p.name in self.state.failed,
                    warmup_status=warmup_statuses.get(p.name),
                    on_warmup=self.h.on_warmup,
                    on_warmup_stop=self.h.on_warmup_stop,
                    on_leak_test=self.h.on_leak_test,
                    on_extensions=self.h.on_extensions,
                    on_tag=self.h.on_tag,
                )
                for p in page_profiles
            ]
            if page_profiles
            else [self._build_empty_or_no_results()]
        )
        rebuild_bulk_bar(
            r.bulk_bar,
            self.state,
            page_profiles,
            {
                "launch": self.h.on_bulk_launch,
                "stop": self.h.on_bulk_stop,
                "delete": self.h.on_bulk_delete,
                "select_page": self.h.on_select_all_page,
                "deselect_page": self.h.on_deselect_page,
                "clear": self.h.on_clear_selection,
            },
        )
        self._set_subtitle(r.content_subtitle)
        r.page_label.value = get_string(
            "page_of",
            current=self.state.current_page,
            total=total_pages,
        )
        r.prev_btn.disabled = self.state.current_page <= 1
        r.next_btn.disabled = self.state.current_page >= total_pages
        self._safe_update()

    @staticmethod
    def _device_label(name: str) -> str:
        info = fingerprint.summary(os.path.join(DATA_DIR, name))
        if not info:
            return ""
        cpu = f"{info['hardware_concurrency']} CPU"
        return f"{info['screen']} · {cpu}" if info.get("screen") else cpu

    def _build_empty_or_no_results(self) -> ft.Control:
        if self.pm.profiles:
            return ft.Container(
                padding=ft.Padding.symmetric(vertical=56, horizontal=24),
                alignment=ft.Alignment(0, 0),
                content=ft.Column(
                    tight=True,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=12,
                    controls=[
                        ft.Icon(
                            ft.Icons.SEARCH_OFF_OUTLINED,
                            size=40,
                            color=COLORS["text_dim"],
                        ),
                        ft.Text(
                            get_string(
                                "no_search_results",
                                query=self.state.search_query or self.state.tag_filter,
                            )
                            if self.state.search_query or self.state.tag_filter
                            else get_string("no_filter_results"),
                            size=14,
                            color=COLORS["text_sub"],
                        ),
                        ft.OutlinedButton(
                            get_string("clear_filters"),
                            on_click=lambda _: self._clear_filters(),
                        ),
                    ],
                ),
            )
        return build_empty_state(lambda _: self.h.open_add_dialog())

    def _clear_filters(self) -> None:
        self.filter = "all"
        self.state.search_query = ""
        self.state.tag_filter = ""
        if self.refs and self.refs.search_field is not None:
            self.refs.search_field.value = ""
        self._refresh_profiles()

    def _change_page(self, delta: int) -> None:
        self.state.current_page += delta
        self._refresh_profiles()

    def _set_subtitle(self, text: ft.Text) -> None:
        """ "10 profile · 2 đang chạy", the running count in stamp violet."""
        c, r = len(self.pm.profiles), self.bl.running_count()
        head = get_string("profiles_configured", count=c) + " · "
        text.value = None
        text.spans = (
            [
                ft.TextSpan(head),
                ft.TextSpan(str(r), ft.TextStyle(color=COLORS["live"], font_family=FONT_SEMIBOLD)),
                ft.TextSpan(" " + get_string("profiles_running_suffix")),
            ]
            if r
            else [ft.TextSpan(head + get_string("profiles_none_running"))]
        )

    def _update_stats(self) -> None:
        r = self.refs
        if r:
            cnt = self.bl.running_count()
            r.stats_text.value = get_string(
                "total_profiles",
                count=len(self.pm.profiles),
            )
            r.running_text.value = (
                get_string("browsers_running", count=cnt)
                if cnt
                else get_string("no_active_sessions")
            )

    def _log(self, message: str) -> None:
        logger.info(message)
        if self.state.add_log(message):
            self.state.schedule_refresh()

    def _flush_log(self) -> None:
        text = self.state.flush_log()
        if text is not None and self.refs:
            lines = text.split("\n")
            sidebar_lines = lines[-6:]
            self.refs.log_text.value = "\n".join(sidebar_lines)
            self.refs.log_column.height = max(72, len(sidebar_lines) * 18 + 20)
            self.refs.log_column.visible = bool(sidebar_lines) and not self.state.log_collapsed

    def _safe_update(self) -> None:
        if not self.page:
            return
        try:
            with self.state._ui_update_lock:
                self.page.update()
        except Exception as e:
            logger.error("Error updating UI: %s", e)

    async def _ui_reconcile_loop(self) -> None:
        while self.page:
            try:
                running_now = self.bl.running_profile_names()
                changed = running_now != self.state._last_running_snapshot
                if changed:
                    self.state._last_running_snapshot = running_now
                # A running warm-up moves (sites done, current site) with no
                # other event to trigger a refresh: re-render at most 1/s
                # while one is active so the row's progress stays live.
                warmup_active = bool(
                    self.warmup is not None
                    and any(s["state"] == "running" for s in self.warmup.statuses().values())
                )
                if warmup_active and time.monotonic() - self._last_warmup_refresh >= 1.0:
                    self._last_warmup_refresh = time.monotonic()
                    changed = True
                # The background update check finishes with no other event:
                # a state change (available/staged/offline) re-renders so
                # the banner and the rail label appear on their own.
                update_state = self.update.status()["state"] if self.update is not None else None
                if update_state != self._last_update_state:
                    self._last_update_state = update_state
                    changed = True
                if changed or self.state.consume_refresh():
                    self._refresh_profiles()
            except Exception as e:
                logger.error("Error in UI reconcile loop: %s", e)
            await asyncio.sleep(0.12)

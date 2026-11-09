"""Event handlers extracted from App for Single Responsibility compliance."""

from collections.abc import Callable

import flet as ft

from ..core.strings import get_string
from ..interfaces.protocols import IBrowserLauncher, IProfileManager, IProxyService
from ..services.licence import LicenceService
from ..services.vault import VaultService
from .actions.browser import launch_or_stop
from .actions.bulk import bulk_delete_profiles, bulk_launch_profiles, bulk_stop_profiles
from .actions.cookies import manage_cookies
from .actions.profile import add_profile, delete_profile, edit_profile
from .actions.transfer import export_profile, import_profile
from .dialogs import (
    open_extensions_dialog,
    open_leaktest_dialog,
    open_licence_dialog,
    open_log_dialog,
    open_rpa_dialog,
    open_sync_dialog,
    open_update_dialog,
    open_vault_dialog,
    open_warmup_dialog,
    stop_warmup,
)
from .refs import UIRefs
from .state import AppState


class AppHandlers:
    """Decoupled event-handler object wired to the App's dependencies."""

    def __init__(
        self,
        pm: IProfileManager,
        bl: IBrowserLauncher,
        ps: IProxyService,
        state: AppState,
        get_page: Callable[[], ft.Page | None],
        get_refs: Callable[[], UIRefs | None],
        log_fn: Callable[[str], None],
        refresh_fn: Callable[[], None],
        get_page_profiles: Callable[[], tuple],
        warmup_service=None,
        licence_service: LicenceService | None = None,
        update_service=None,
        vault_service: VaultService | None = None,
        rebuild_fn: Callable[[], None] | None = None,
    ) -> None:
        self._pm = pm
        self._bl = bl
        self._ps = ps
        self._state = state
        self._get_page = get_page
        self._get_refs = get_refs
        self._log = log_fn
        self._refresh = refresh_fn
        self._get_page_profiles = get_page_profiles
        self._warmup = warmup_service
        self._licence = licence_service
        self._update = update_service
        self._vault = vault_service
        self._rebuild = rebuild_fn

    def on_launch(self, name: str) -> None:
        launch_or_stop(name, self._pm, self._bl, self._state, self._log)

    def on_delete(self, name: str) -> None:
        page = self._get_page()
        assert page is not None
        delete_profile(page, name, self._pm, self._log, self._refresh)

    def on_edit(self, name: str) -> None:
        page = self._get_page()
        assert page is not None
        edit_profile(
            page,
            name,
            self._pm,
            self._bl,
            self._ps,
            self._log,
            self._refresh,
        )

    def on_cookies(self, name: str) -> None:
        page = self._get_page()
        refs = self._get_refs()
        assert page is not None and refs is not None
        manage_cookies(page, name, refs.file_picker, self._pm, self._bl, self._log)

    def open_add_dialog(self) -> None:
        page = self._get_page()
        assert page is not None
        add_profile(
            page,
            self._pm,
            self._ps,
            self._log,
            self._refresh,
            self._licence,
            on_licence_changed=self._rebuild,
        )

    def on_tag(self, tag: str) -> None:
        """Clicking a tag chip on a row filters the list by that tag.

        Exact tag match (the manager's find_by_tag / API ?tag= filter):
        tag "work" must not match a profile tagged "network" or named
        "workshop", which a substring search would. The free-text search
        box stays a substring search; typing in it clears this filter
        (see App._on_search).
        """
        page = self._get_page()
        refs = self._get_refs()
        assert page is not None and refs is not None
        refs.search_field.value = tag
        self._state.tag_filter = tag.strip().lower()
        self._state.search_query = ""
        self._state.current_page = 1
        self._refresh()

    # --- Feature dialogs ---------------------------------------------------

    def on_warmup(self, name: str) -> None:
        page = self._get_page()
        assert page is not None and self._warmup is not None
        profile = self._pm.profiles.get(name)
        if profile is None:
            return
        open_warmup_dialog(page, profile, self._warmup, self._log)

    def on_warmup_stop(self, name: str) -> None:
        if self._warmup is None:
            return
        stop_warmup(self._warmup, name, self._log)

    def on_leak_test(self, name: str) -> None:
        page = self._get_page()
        assert page is not None
        if not self._bl.is_running(name):
            self._log(get_string("leak_test_not_running"))
            return
        open_leaktest_dialog(page, name, self._bl, self._log)

    def on_extensions(self, name: str) -> None:
        page = self._get_page()
        refs = self._get_refs()
        assert page is not None and refs is not None
        profile = self._pm.profiles.get(name)
        if profile is None:
            return
        open_extensions_dialog(page, profile, self._bl, refs.file_picker, self._log)

    def on_sync(self) -> None:
        page = self._get_page()
        assert page is not None
        open_sync_dialog(page, self._pm, self._bl, self._log)

    def on_cloud_sync(self) -> None:
        """Cloud Sync is not built yet: show the notice and do nothing else.

        No server call, no account, no sync — the sidebar/panel button is a
        placeholder until the owner decides to build it.
        """
        page = self._get_page()
        assert page is not None
        page.show_dialog(
            ft.SnackBar(
                ft.Text(get_string("cloud_sync_coming_soon")),
                duration=ft.Duration(seconds=3),
            )
        )

    def on_rpa(self) -> None:
        page = self._get_page()
        assert page is not None
        open_rpa_dialog(page, self._bl, self._log)

    def on_licence(self) -> None:
        page = self._get_page()
        assert page is not None
        service = self._licence or getattr(self._pm, "licence_service", None)
        if service is None:
            return
        open_licence_dialog(page, service, len(self._pm.profiles), on_changed=self._rebuild)

    def on_update(self) -> None:
        page = self._get_page()
        assert page is not None
        service = self._update
        if service is None:
            return
        open_update_dialog(page, service, on_changed=self._rebuild)

    def on_vault(self) -> None:
        page = self._get_page()
        assert page is not None
        service = self._vault or getattr(self._pm, "vault_service", None)
        if service is None:
            return
        open_vault_dialog(page, service, self._pm, on_changed=self._rebuild)

    async def on_import(self, _: ft.ControlEvent | None = None) -> None:
        refs = self._get_refs()
        assert refs is not None
        await import_profile(refs.file_picker, self._pm, self._log, self._refresh)

    def on_export_open(self) -> None:
        page = self._get_page()
        refs = self._get_refs()
        assert page is not None and refs is not None
        export_profile(page, refs.file_picker, self._pm, self._log)

    # --- Selection handlers ---

    def on_toggle_select(self, name: str) -> None:
        self._state.toggle_selection(name)
        self._state.schedule_refresh()

    def on_select_all_page(self) -> None:
        _, page_profiles, _ = self._get_page_profiles()
        self._state.select_all([p.name for p in page_profiles])
        self._state.schedule_refresh()

    def on_deselect_page(self) -> None:
        _, page_profiles, _ = self._get_page_profiles()
        for p in page_profiles:
            if self._state.is_selected(p.name):
                self._state.toggle_selection(p.name)
        self._state.schedule_refresh()

    def on_clear_selection(self) -> None:
        self._state.clear_selection()
        self._state.schedule_refresh()

    # --- Bulk action handlers ---

    def on_bulk_delete(self) -> None:
        page = self._get_page()
        assert page is not None
        selected = self._state.selected_names()
        # Like the web panel and the API: a running profile is never deleted.
        if running := [n for n in selected if self._bl.is_running(n)]:
            self._log(get_string("bulk_skip_running", count=len(running)))
        if names := [n for n in selected if not self._bl.is_running(n)]:
            bulk_delete_profiles(
                page,
                names,
                self._pm,
                self._log,
                self._refresh,
                on_done=self._state.clear_selection,
            )

    def on_bulk_launch(self) -> None:
        if names := list(self._state.selected_names()):
            bulk_launch_profiles(names, self._pm, self._bl, self._state, self._log)

    def on_bulk_stop(self) -> None:
        if names := list(self._state.selected_names()):
            bulk_stop_profiles(names, self._pm, self._bl, self._state, self._log)

    # --- Log handlers ---

    def toggle_log(self) -> None:
        page = self._get_page()
        refs = self._get_refs()
        assert refs is not None and page is not None
        self._state.log_collapsed = not self._state.log_collapsed
        has_content = bool(refs.log_text.value)
        refs.log_column.visible = has_content and not self._state.log_collapsed
        refs.log_toggle_btn.icon = (
            ft.Icons.KEYBOARD_ARROW_RIGHT
            if self._state.log_collapsed
            else ft.Icons.KEYBOARD_ARROW_DOWN
        )
        page.update()

    def open_log_fullscreen(self) -> None:
        page = self._get_page()
        assert page is not None
        open_log_dialog(page, self._state.get_all_log_lines())

from collections.abc import Callable

import flet as ft

from ...core.strings import get_string
from ...interfaces.protocols import IBrowserLauncher, IProfileManager, IProxyService
from ...services.browser import chrome_prefetch
from ...services.licence import LicenceService
from ..dialogs import open_confirm_dialog, open_profile_dialog
from ..dialogs.licence import open_licence_dialog


def delete_profile(
    page: ft.Page,
    name: str,
    pm: IProfileManager,
    log: Callable[[str], None],
    refresh: Callable[[], None],
) -> None:
    def do_delete() -> None:
        pm.delete_profile(name)
        log(get_string("deleted_profile", name=name))
        refresh()

    open_confirm_dialog(page, name, do_delete)


def edit_profile(
    page: ft.Page,
    name: str,
    pm: IProfileManager,
    bl: IBrowserLauncher,
    ps: IProxyService,
    log: Callable[[str], None],
    refresh: Callable[[], None],
) -> None:
    profile = pm.profiles.get(name)
    if not profile:
        return
    original = profile.name

    def on_save(
        new_name: str,
        new_proxy: str,
        new_os: str,
        timezone: str,
        locale: str,
        _engine: str,
        notes: str,
        tags: list[str],
    ) -> str | None:
        if new_name != original and bl.is_running(original):
            return get_string("stop_before_rename")
        if pm.update_profile(original, new_name, new_proxy, new_os, timezone, locale, notes, tags):
            log(get_string("updated_profile", old=original, new=new_name))
            refresh()
            return None
        return get_string("update_failed")

    open_profile_dialog(page, ps, on_save, profile)


def _licence_service(pm: IProfileManager, service: LicenceService | None) -> LicenceService | None:
    """The licence service for the create gate: the one the app passes in,
    else the one attached to the profile manager (the Container attaches
    one); None means no enforcement (bare manager)."""
    if service is not None:
        return service
    return getattr(pm, "licence_service", None)


def _limit_reached(pm: IProfileManager, service: LicenceService | None) -> bool:
    """True when the free tier is full and no Pro key is active."""
    check = getattr(pm, "can_create_profile", None)
    if callable(check):
        return not check()[0]
    svc = _licence_service(pm, service)
    if svc is None:
        return False
    return not svc.can_create_profile(len(pm.profiles))[0]


def add_profile(
    page: ft.Page,
    pm: IProfileManager,
    ps: IProxyService,
    log: Callable[[str], None],
    refresh: Callable[[], None],
    licence_service: LicenceService | None = None,
    on_licence_changed: Callable[[], None] | None = None,
) -> None:
    def on_save(
        name: str,
        proxy: str,
        os_type: str,
        timezone: str,
        locale: str,
        engine: str,
        notes: str,
        tags: list[str],
    ) -> str | None:
        if engine == "chrome" and (reason := chrome_prefetch.unsupported_reason()):
            return get_string("chrome_engine_unsupported", reason=reason)
        if pm.add_profile(name, proxy, os_type, timezone, locale, engine, notes, tags):
            log(get_string("created_profile", name=name))
            if engine == "chrome":
                chrome_prefetch.start(log)
            refresh()
            return None
        # add_profile returns False for a duplicate name AND for a full
        # free tier: tell the two apart so the user gets the right fix.
        if _limit_reached(pm, licence_service):
            return get_string("licence_free_limit_notice")
        return get_string("profile_exists")

    def open_create_dialog() -> None:
        open_profile_dialog(page, ps, on_save)

    # The 6th profile on the free tier opens the activation popup instead
    # of the create dialog; a successful activation opens the create dialog.
    if _limit_reached(pm, licence_service):
        service = _licence_service(pm, licence_service)
        if service is not None:
            open_licence_dialog(
                page,
                service,
                len(pm.profiles),
                on_activated=open_create_dialog,
                on_changed=on_licence_changed,
            )
            return
    open_create_dialog()

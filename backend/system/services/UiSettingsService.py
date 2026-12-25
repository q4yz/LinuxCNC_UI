"""Central UI settings — service between ``routers/ui_settings.py`` and
:class:`core.UiSettingsStore.UiSettingsStore` (backed by ``users.db``).

Translates store errors into HTTP errors (bad key / oversized value →
400, unset key → 404) so the router stays a thin edge.

**Whose settings** (``*_for``): all settings live in the ``user_settings``
table of ``users.db`` (``core.users_db``). Admin writes go into the shared
scope (``""``, also what the backends read). A user (role ``user``) sees
the shared set with their own rows on top; resetting one brings back the
admin's. Viewers and the agent see the shared set only. :data:`MACHINE_KEYS`
are machine-wide (a backend reads them): only an admin changes them.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import HTTPException

from core.UiSettingsStore import (
    InvalidSettingKeyError,
    SettingValueTooLargeError,
    UiSettingsStore,
)
from core.users_db import SHARED_SETTINGS_OWNER
from exceptions import BadRequestError, NotFoundError

#: Machine-wide settings (a backend reads them from the shared set, or
#: they describe the machine itself): exact
#: keys, or a namespace ending in ".".
MACHINE_KEYS = (
    "camera.ip_camera_url", "camera.default_device_id", "machine.autostart", "assistant.", "slicer.",
    "timelapse.enabled", "viewer.machine_parts",
)


# @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
def is_machine_key(key: str) -> bool:
    return any(key.startswith(k) if k.endswith(".") else key == k for k in MACHINE_KEYS)


# @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
def _owner(name: str, role: str) -> str:
    """The DB scope a caller's writes belong to: ``name`` for users,
    :data:`SHARED_SETTINGS_OWNER` (``""``) for admins."""
    return name if role == "user" else SHARED_SETTINGS_OWNER


class UiSettingsService:
    def __init__(self, store: Optional[UiSettingsStore] = None) -> None:
        self._store = store if store is not None else UiSettingsStore()

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    def read_all(self) -> Dict[str, Any]:
        return self._store.read_all()

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    def read(self, key: str) -> Any:
        try:
            if not self._store.has_key(key):
                raise NotFoundError(f"Setting {key!r} is not set")
            return self._store.read_key(key)
        except InvalidSettingKeyError as exc:
            raise BadRequestError(str(exc)) from exc

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    def write(self, key: str, value: Any, *, owner: str = SHARED_SETTINGS_OWNER) -> Any:
        """Persist ``value`` under ``owner`` and return what was stored."""
        try:
            return self._store.write_key(key, value, owner=owner)
        except (InvalidSettingKeyError, SettingValueTooLargeError) as exc:
            raise BadRequestError(str(exc)) from exc

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    def reset(self, key: str, *, owner: str = SHARED_SETTINGS_OWNER) -> None:
        try:
            self._store.delete_key(key, owner=owner)
        except InvalidSettingKeyError as exc:
            raise BadRequestError(str(exc)) from exc

    # -- per caller -------------------------------------------------------- #

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    def _own(self, name: str, role: str) -> Dict[str, Any]:
        who = _owner(name, role)
        if who == SHARED_SETTINGS_OWNER:
            return {}
        return {k: v for k, v in self._store.read_all(owner=who).items() if not is_machine_key(k)}

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    def read_all_for(self, name: str, role: str) -> Dict[str, Any]:
        return {**self.read_all(), **self._own(name, role)}

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    def personal_keys(self, name: str, role: str) -> List[str]:
        return sorted(self._own(name, role))

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    def read_for(self, name: str, role: str, key: str) -> Any:
        own = self._own(name, role)
        if key in own:
            return own[key]
        return self.read(key)

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    def write_for(self, name: str, role: str, key: str, value: Any) -> Any:
        who = _owner(name, role)
        if who != SHARED_SETTINGS_OWNER and is_machine_key(key):
            raise HTTPException(403, f"{key!r} is set by the admin for the whole machine")
        return self.write(key, value, owner=who)

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    def reset_for(self, name: str, role: str, key: str) -> None:
        """A user: back to the admin's value; an admin: the shared value unset."""
        self.reset(key, owner=_owner(name, role))


_SERVICE_INSTANCE: Optional[UiSettingsService] = None


# @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
def get_ui_settings_service() -> UiSettingsService:
    """Process-wide service (lazy). Tests swap it via :func:`set_ui_settings_service`."""
    global _SERVICE_INSTANCE
    if _SERVICE_INSTANCE is None:
        _SERVICE_INSTANCE = UiSettingsService()
    return _SERVICE_INSTANCE


# @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
def set_ui_settings_service(service: Optional[UiSettingsService]) -> None:
    global _SERVICE_INSTANCE
    _SERVICE_INSTANCE = service


__all__ = ["UiSettingsService", "get_ui_settings_service", "set_ui_settings_service"]

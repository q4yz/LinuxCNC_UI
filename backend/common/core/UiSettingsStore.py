"""The single UI settings store: backed by SQLite (``core.users_db``).

Shared (admin / machine-wide) settings live in the ``user_settings`` table
of ``users.db`` under :data:`core.users_db.SHARED_SETTINGS_OWNER` (``""``),
alongside per-user personal settings. The frontend owns every setting's type,
default and validation (``frontend/src/settings``); this module only guarantees:

* keys are namespaced identifiers (``camera.ip_camera_url``);
* values are JSON and bounded in size;
* reads/writes are transactional via SQLite WAL, so other processes
  (``ui_settings_reader``) see every saved value immediately.

A key that was never written is simply *unset* — there are no backend defaults.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional, Union

from core.users_db import SHARED_SETTINGS_OWNER, UserStore, get_user_store

logger = logging.getLogger(__name__)

#: ``<namespace>.<name>[.<more>]`` — lowercase, digits, underscores.
KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")
#: Upper bound for one serialized value — settings are small; this only
#: stops a buggy client from bloating the database.
MAX_VALUE_BYTES = 64 * 1024


class InvalidSettingKeyError(ValueError):
    pass


class SettingValueTooLargeError(ValueError):
    pass


# @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
def validate_key(key: str) -> str:
    if not isinstance(key, str) or not KEY_PATTERN.match(key):
        raise InvalidSettingKeyError(
            f"Invalid setting key {key!r}: expected a namespaced id like 'camera.ip_camera_url'"
        )
    return key


# @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
def validate_value(key: str, value: Any) -> Any:
    """Ensure ``value`` is JSON-serializable and within :data:`MAX_VALUE_BYTES`."""
    encoded = json.dumps(value)
    if len(encoded.encode("utf-8")) > MAX_VALUE_BYTES:
        raise SettingValueTooLargeError(
            f"Setting {key!r} value exceeds {MAX_VALUE_BYTES} bytes"
        )
    return json.loads(encoded)


class UiSettingsStore:
    """Read/write access to one scope of UI settings in SQLite ``users.db``."""

    def __init__(
        self,
        store_or_path: Union[UserStore, Path, str, None] = None,
        owner: str = SHARED_SETTINGS_OWNER,
    ) -> None:
        if isinstance(store_or_path, UserStore):
            self._user_store: Optional[UserStore] = store_or_path
        elif store_or_path is not None:
            self._user_store = UserStore(Path(store_or_path))
        else:
            self._user_store = None
        self._owner = owner

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    @property
    def _db(self) -> UserStore:
        return self._user_store if self._user_store is not None else get_user_store()

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    @property
    def path(self) -> Path:
        return self._db.path

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    def read_all(self, owner: Optional[str] = None) -> Dict[str, Any]:
        who = self._owner if owner is None else owner
        if not self._db.path.exists():
            return {}
        try:
            return dict(self._db.settings(who))
        except (sqlite3.Error, OSError) as exc:
            logger.warning("UI settings: %s unreadable (%s) — treating as empty", self._db.path, exc)
            return {}

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    def has_key(self, key: str, owner: Optional[str] = None) -> bool:
        validate_key(key)
        return key in self.read_all(owner)

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    def read_key(self, key: str, default: Any = None, owner: Optional[str] = None) -> Any:
        validate_key(key)
        return self.read_all(owner).get(key, default)

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    def write_key(self, key: str, value: Any, owner: Optional[str] = None) -> Any:
        """Persist ``value`` under ``key``; returns the stored value."""
        validate_key(key)
        normalized = validate_value(key, value)
        who = self._owner if owner is None else owner
        self._db.set_setting(who, key, normalized)
        return normalized

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    def delete_key(self, key: str, owner: Optional[str] = None) -> bool:
        """Remove ``key`` (back to the default). True if it existed."""
        validate_key(key)
        who = self._owner if owner is None else owner
        if not self._db.path.exists():
            return False
        return self._db.delete_setting(who, key)

    # @intent:INT-0021 UI settings are namespaced JSON values in users.db; the frontend owns their types and defaults
    def invalidate(self) -> None:
        """No-op: SQLite reads are uncached."""


__all__ = [
    "UiSettingsStore",
    "InvalidSettingKeyError",
    "SettingValueTooLargeError",
    "validate_key",
    "validate_value",
    "KEY_PATTERN",
    "MAX_VALUE_BYTES",
]

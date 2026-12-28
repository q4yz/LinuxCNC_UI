"""Read one shared UI setting by key from any process — uncached."""
from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any, Optional

from core.users_db import SHARED_SETTINGS_OWNER, UserStore, get_user_store

logger = logging.getLogger(__name__)


# @intent:INT-0127 Read one shared UI setting by key from any process — uncached
def read_ui_setting(key: str, default: Any = None, path: Optional[Path] = None) -> Any:
    """Return the stored shared value for ``key``, or ``default`` when unset/unreadable."""
    store = UserStore(Path(path)) if path is not None else get_user_store()
    if not store.path.exists():
        return default
    try:
        return store.settings(SHARED_SETTINGS_OWNER).get(key, default)
    except (sqlite3.Error, OSError) as exc:
        logger.warning("UI settings: cannot read %s (%s) — using default for %s", store.path, exc, key)
        return default


__all__ = ["read_ui_setting"]

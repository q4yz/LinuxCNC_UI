"""User accounts (#131): a SQLite database both backends read.

``backend/data/users.db`` (``LINUXCNC_UI_USERS_DB`` overrides it). The
system backend creates and changes accounts; the machine backend only
reads them to check a session token (:mod:`core.session_token`).

An account is a name, a password (scrypt) and a role (``admin``,
``user`` or ``viewer``; :mod:`core.permissions`). Like SSH on a fresh
system there is always a login: an empty database gets the default
admin ``remora`` / ``remora`` (change its password). Deleting
``users.db`` brings that default back — the way out when locked out. ``token_version``
revokes every session token of the account when it changes (password
changed, "log out everywhere"); a deleted account's tokens fail too.
"""
from __future__ import annotations

from typing import Dict, List

import base64
import hashlib
import json
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from core.secret_file import DATA_DIR

ENV = "LINUXCNC_UI_USERS_DB"
DEFAULT_PATH = DATA_DIR / "users.db"

#: The roles an account can have (the agent is not an account).
ACCOUNT_ROLES = ("admin", "user", "viewer")
NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.@-]{1,64}$")
MIN_PASSWORD = 4
MAX_PASSWORD = 256

#: The account an empty database starts with (name, password, role).
DEFAULT_USER = ("remora", "remora", "admin")

# scrypt cost: ~16 MiB, well under a second on a Raspberry Pi
_N, _R, _P = 2**14, 8, 1

#: A slicer's API key (OctoPrint upload): ``lcu_`` + random, stored as its
#: SHA-256 only; ``prefix`` (the first characters) to tell them apart.
_API_KEY_SCHEMA = """
CREATE TABLE IF NOT EXISTS api_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL COLLATE NOCASE,
    label TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    prefix TEXT NOT NULL,
    created_at REAL NOT NULL,
    last_used REAL
)
"""
API_KEY_PREFIX = "lcu_"

#: Reserved ``user_settings.name`` for shared (admin / machine-wide) UI settings.
#: Empty string cannot collide with any account name (``NAME_PATTERN`` requires >= 1 char).
SHARED_SETTINGS_OWNER = ""

_SETTINGS_SCHEMA = """
CREATE TABLE IF NOT EXISTS user_settings (
    name TEXT NOT NULL COLLATE NOCASE,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (name, key)
)
"""

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    name TEXT PRIMARY KEY COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL,
    token_version INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
)
"""


class UserError(ValueError):
    """An account change that is not allowed (shown to the operator)."""


@dataclass(frozen=True, slots=True)
class Account:
    name: str
    role: str
    token_version: int


# @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return f"scrypt${_N}${_R}${_P}${b64(salt)}${b64(digest)}"


# @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                                dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


# @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
def _check_name(name: str) -> str:
    name = (name or "").strip()
    if not NAME_PATTERN.match(name):
        raise UserError("User names are 1-64 letters, digits or _ . @ -")
    return name


# @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
def _check_password(password: str) -> str:
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise UserError(f"Passwords are {MIN_PASSWORD} to {MAX_PASSWORD} characters")
    return password


# @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
def _check_role(role: str) -> str:
    if role not in ACCOUNT_ROLES:
        raise UserError(f"Role must be one of {', '.join(ACCOUNT_ROLES)}")
    return role


class UserStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path or os.environ.get(ENV) or DEFAULT_PATH)
        self._lock = threading.Lock()
        self._ready = False

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def _migrate_legacy_settings(self, conn: sqlite3.Connection) -> None:
        """One-time import of a legacy ``settings.json`` sibling into the shared
        ``user_settings`` scope (``INSERT OR IGNORE`` so DB values win)."""
        legacy = self.path.parent / "settings.json"
        if legacy == self.path or not legacy.exists():
            return
        try:
            data = json.loads(legacy.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        for key, value in data.items():
            if isinstance(key, str):
                conn.execute(
                    "INSERT OR IGNORE INTO user_settings (name, key, value) VALUES (?, ?, ?)",
                    (SHARED_SETTINGS_OWNER, key, json.dumps(value)),
                )

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=5)
        if not self._ready:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(_SCHEMA)
            conn.execute(_SETTINGS_SCHEMA)
            conn.execute(_API_KEY_SCHEMA)
            if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None:
                name, password, role = DEFAULT_USER
                # OR IGNORE: both backends may start on an empty database together
                conn.execute("INSERT OR IGNORE INTO users (name, password_hash, role, created_at) VALUES (?, ?, ?, ?)",
                             (name, hash_password(password), role, time.time()))
            self._migrate_legacy_settings(conn)
            conn.commit()
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
            self._ready = True
        return conn

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def _query(self, sql: str, args: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(sql, args).fetchall()
                conn.commit()
                return rows
            finally:
                conn.close()

    # -- reading ----------------------------------------------------------- #

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def get(self, name: str) -> Account | None:
        rows = self._query("SELECT name, role, token_version FROM users WHERE name = ?", (name,))
        if not rows:
            return None
        n, role, ver = rows[0]
        return Account(str(n), str(role), int(ver))  # type: ignore[call-overload]

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def list(self) -> list[Account]:
        rows = self._query("SELECT name, role, token_version FROM users ORDER BY name COLLATE NOCASE")
        return [Account(str(n), str(r), int(v)) for n, r, v in rows]  # type: ignore[call-overload]

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def authenticate(self, name: str, password: str) -> Account | None:
        rows = self._query("SELECT name, role, token_version, password_hash FROM users WHERE name = ?", (name or "",))
        if not rows:
            # same work as a real check: a wrong name takes as long as a wrong password
            verify_password(password or "", hash_password("x"))
            return None
        n, role, ver, stored = rows[0]
        if not verify_password(password or "", str(stored)):
            return None
        return Account(str(n), str(role), int(ver))  # type: ignore[call-overload]

    # -- changing ---------------------------------------------------------- #

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def create(self, name: str, password: str, role: str) -> Account:
        name, role = _check_name(name), _check_role(role)
        digest = hash_password(_check_password(password))
        try:
            self._query("INSERT INTO users (name, password_hash, role, created_at) VALUES (?, ?, ?, ?)",
                        (name, digest, role, time.time()))
        except sqlite3.IntegrityError:
            raise UserError(f"User '{name}' exists already") from None
        account = self.get(name)
        assert account is not None
        return account

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def uses_default_password(self, name: str) -> bool:
        """The default account still has its default password (warn)."""
        default_name, default_password, _ = DEFAULT_USER
        return name.lower() == default_name and self.authenticate(name, default_password) is not None

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def set_password(self, name: str, password: str) -> None:
        """New password; every session token of the account ends."""
        digest = hash_password(_check_password(password))
        self._require(name)
        self._query("UPDATE users SET password_hash = ?, token_version = token_version + 1 WHERE name = ?",
                    (digest, name))

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def set_role(self, name: str, role: str) -> None:
        _check_role(role)
        account = self._require(name)
        if account.role == "admin" and role != "admin" and self._admins() <= 1:
            raise UserError("The last admin cannot lose the admin role")
        self._query("UPDATE users SET role = ? WHERE name = ?", (role, name))

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def revoke_sessions(self, name: str) -> None:
        self._require(name)
        self._query("UPDATE users SET token_version = token_version + 1 WHERE name = ?", (name,))

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def delete(self, name: str) -> None:
        account = self._require(name)
        if account.role == "admin" and self._admins() <= 1:
            raise UserError("The last admin cannot be deleted")
        self._query("DELETE FROM users WHERE name = ?", (name,))
        self._query("DELETE FROM user_settings WHERE name = ?", (name,))
        self._query("DELETE FROM api_keys WHERE name = ?", (name,))

    # -- personal UI settings (services.UiSettingsService) --------------- #

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def settings(self, name: str) -> dict[str, object]:
        """The account's own settings (JSON values), ``{}`` without any."""
        rows = self._query("SELECT key, value FROM user_settings WHERE name = ?", (name,))
        out: dict[str, object] = {}
        for key, value in rows:
            try:
                out[str(key)] = json.loads(str(value))
            except ValueError:
                continue
        return out

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def set_setting(self, name: str, key: str, value: object) -> None:
        self._query("INSERT OR REPLACE INTO user_settings (name, key, value) VALUES (?, ?, ?)",
                    (name, key, json.dumps(value)))

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def delete_setting(self, name: str, key: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM user_settings WHERE name = ? AND key = ?", (name, key))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # -- API keys (a slicer's OctoPrint upload) ---------------------------- #

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    @staticmethod
    def _key_hash(key: str) -> str:
        import hashlib

        return hashlib.sha256(key.encode()).hexdigest()

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def create_api_key(self, name: str, label: str) -> tuple[str, dict[str, object]]:
        """A new key for ``name``: ``(key, row)`` — the key itself only now."""
        import secrets

        self._require(name)
        label = (label or "").strip()[:64] or "slicer"
        key = API_KEY_PREFIX + secrets.token_urlsafe(32)
        now = time.time()
        self._query(
            "INSERT INTO api_keys (name, label, key_hash, prefix, created_at) VALUES (?, ?, ?, ?, ?)",
            (name, label, self._key_hash(key), key[:10], now),
        )
        rows = self._query("SELECT id FROM api_keys WHERE key_hash = ?", (self._key_hash(key),))
        return key, {"id": int(rows[0][0]), "label": label, "prefix": key[:10], "created_at": now, "last_used": None}  # type: ignore[call-overload]

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def api_keys(self, name: str) -> "List[Dict[str, object]]":
        rows = self._query(
            "SELECT id, label, prefix, created_at, last_used FROM api_keys WHERE name = ? ORDER BY id", (name,))
        return [{"id": r[0], "label": r[1], "prefix": r[2], "created_at": r[3], "last_used": r[4]} for r in rows]

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def delete_api_key(self, name: str, key_id: int) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM api_keys WHERE id = ? AND name = ?", (key_id, name))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def account_for_api_key(self, key: str) -> Account | None:
        """The account an API key belongs to (its role read now), or ``None``."""
        if not key.startswith(API_KEY_PREFIX):
            return None
        digest = self._key_hash(key)
        rows = self._query("SELECT id, name FROM api_keys WHERE key_hash = ?", (digest,))
        if not rows:
            return None
        key_id, name = rows[0]
        self._query("UPDATE api_keys SET last_used = ? WHERE id = ?", (time.time(), key_id))
        return self.get(str(name))

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def _require(self, name: str) -> Account:
        account = self.get(name)
        if account is None:
            raise UserError(f"No user '{name}'")
        return account

    # @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
    def _admins(self) -> int:
        return int(self._query("SELECT COUNT(*) FROM users WHERE role = 'admin'")[0][0])  # type: ignore[call-overload]


_STORE: UserStore | None = None


# @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
def get_user_store() -> UserStore:
    global _STORE
    if _STORE is None:
        _STORE = UserStore()
    return _STORE


# @intent:INT-0020 Accounts live in one SQLite users.db with a default admin that always exists
def set_user_store(store: UserStore | None) -> None:
    """Tests: point both backends' checks at another database."""
    global _STORE
    _STORE = store


__all__ = [
    "ACCOUNT_ROLES", "DEFAULT_USER", "Account", "UserError", "UserStore", "get_user_store", "hash_password", "set_user_store",
    "verify_password",
]

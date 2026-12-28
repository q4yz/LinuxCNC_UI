"""LinuxCNC's own credential: the G-code's user M-code programs
(``machine_config/m_codes/M104`` ..."""
from __future__ import annotations

import hmac
import os
from functools import lru_cache

from core.secret_file import DATA_DIR, read_or_create

ENV = "LINUXCNC_UI_MACHINE_TOKEN"
TOKEN_FILE = DATA_DIR / "machine.token"
#: The name the machine's own calls show under (logs, the agent's view).
MACHINE_USER = "linuxcnc"


# @intent:INT-0122 LinuxCNC's own credential
@lru_cache(maxsize=1)
def machine_token() -> str:
    from_env = os.environ.get(ENV, "").strip()
    if from_env:
        return from_env
    return read_or_create(TOKEN_FILE)


# @intent:INT-0122 LinuxCNC's own credential
def is_machine_token(presented: str) -> bool:
    return bool(presented) and hmac.compare_digest(presented.encode(), machine_token().encode())


__all__ = ["ENV", "MACHINE_USER", "TOKEN_FILE", "is_machine_token", "machine_token"]

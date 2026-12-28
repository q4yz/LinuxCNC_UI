"""The agent's credential: a random token both backends know."""
from __future__ import annotations

import hmac
import os
from functools import lru_cache

from core.secret_file import DATA_DIR, read_or_create

ENV = "LINUXCNC_UI_AGENT_TOKEN"
TOKEN_FILE = DATA_DIR / "agent.token"


# @intent:INT-0116 The agent's credential: a random token both backends know
@lru_cache(maxsize=1)
def agent_token() -> str:
    from_env = os.environ.get(ENV, "").strip()
    if from_env:
        return from_env
    return read_or_create(TOKEN_FILE)


# @intent:INT-0116 The agent's credential: a random token both backends know
def is_agent_token(presented: str) -> bool:
    return bool(presented) and hmac.compare_digest(presented.encode(), agent_token().encode())


__all__ = ["ENV", "TOKEN_FILE", "agent_token", "is_agent_token"]

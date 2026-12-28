"""Reusable field-masking primitives for Pydantic response assembly."""
from __future__ import annotations

from enum import Enum
from typing import Any, Iterable, Optional, Union


class ResponseTier(str, Enum):
    """Available response projection modes."""
    STATIC = "static"
    BASE = "base"
    ALL = "all"

# @intent:INT-0024 Response models are filled per tier and empty tiers drop out of the JSON
def include_if(value: Any, current_mode: Union[ResponseTier, str],target_modes: Iterable[Union[ResponseTier, str]]) -> Optional[Any]:
    if current_mode in target_modes or ResponseTier.ALL in target_modes or current_mode == ResponseTier.ALL:
        return value
    return None

# @intent:INT-0024 Response models are filled per tier and empty tiers drop out of the JSON
def include_base(value: Any, current_mode: Union[ResponseTier, str]) -> Optional[Any]:
    """Shorthand wrapper to include a field ONLY in the 1Hz Base thread."""
    return include_if(value, current_mode, {ResponseTier.BASE})

# @intent:INT-0024 Response models are filled per tier and empty tiers drop out of the JSON
def include_static(value: Any, current_mode: Union[ResponseTier, str]) -> Optional[Any]:
    """Shorthand wrapper to include a field ONLY in the Static config."""
    return include_if(value, current_mode, {ResponseTier.STATIC})

# @intent:INT-0024 Response models are filled per tier and empty tiers drop out of the JSON
def include_both(value: Any, current_mode: Union[ResponseTier, str]) -> Optional[Any]:
    """Shorthand wrapper to include a field in BOTH Base and Static payloads."""
    return include_if(value, current_mode, {ResponseTier.BASE, ResponseTier.STATIC})

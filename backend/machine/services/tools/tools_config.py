from __future__ import annotations

import logging
from typing import Any, Dict, List

from services.machine.HardwareConfigService import HardwareConfigService


from tools_constants import ToolType

logger = logging.getLogger("backend.tools_service")


# @intent:INT-0062 Services read the active machine's hardware.json through shared read-only helpers
def get_tools() -> List[Dict[str, Any]]:
    config_service = HardwareConfigService()
    tools_list = config_service.get_tools()

    out: List[Dict[str, Any]] = []
    for entry in tools_list:
        if not isinstance(entry, dict):
            continue
        if not isinstance(entry.get("id"), str) or not entry["id"]:
            continue
        out.append(entry)
    return out

# @intent:INT-0062 Services read the active machine's hardware.json through shared read-only helpers
def get_tool(tool_id: str) -> Dict[str, Any]:
    return _get_tool(tool_id, get_tools())

# @intent:INT-0062 Services read the active machine's hardware.json through shared read-only helpers
def get_tool_type(tool_type: ToolType) -> List[Dict[str, Any]]:
    target_type = tool_type.value if isinstance(tool_type, ToolType) else tool_type
    return [tool for tool in get_tools()if tool.get("type") == target_type]

# @intent:INT-0062 Services read the active machine's hardware.json through shared read-only helpers
def get_digital_spindle(tool_id: str)-> Dict[str, Any]:
    return _get_tool(tool_id, get_tool_type(ToolType.SPINDLE_DIGITAL))

# @intent:INT-0062 Services read the active machine's hardware.json through shared read-only helpers
def get_analog_spindle(tool_id: str)-> Dict[str, Any]:
    return _get_tool(tool_id, get_tool_type(ToolType.SPINDLE_ANALOG))

# @intent:INT-0062 Services read the active machine's hardware.json through shared read-only helpers
def get_extruder(tool_id: str)-> Dict[str, Any]:
    return _get_tool(tool_id, get_tool_type(ToolType.EXTRUDER))

# @intent:INT-0062 Services read the active machine's hardware.json through shared read-only helpers
def get_heater(tool_id: str) -> Dict[str, Any]:
    """Look up a heating tool by id.

    Returns the matching ``extruder`` or ``heated_bed`` entry — both
    are operator-facing heating surfaces and the canonical
    ``HeaterMapper`` treats them identically.
    """
    try:
        return _get_tool(tool_id, get_tool_type(ToolType.HEATED_BED))
    except KeyError:
        return _get_tool(tool_id, get_tool_type(ToolType.EXTRUDER))

# @intent:INT-0062 Services read the active machine's hardware.json through shared read-only helpers
def get_all_heater()-> List[Dict[str, Any]]:
    return get_tool_type(ToolType.EXTRUDER) + get_tool_type(ToolType.HEATED_BED)

# @intent:INT-0062 Services read the active machine's hardware.json through shared read-only helpers
def _get_tool(tool_id: str, list: List[Dict[str, Any]]) -> Dict[str, Any]:
    for tool in list:
        if tool.get("id") == tool_id:
            return tool
    raise KeyError( f"Tool ID '{tool_id}' not found in the active hardware configuration." )

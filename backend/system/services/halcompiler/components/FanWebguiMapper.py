"""A `kind: "part"` fan's UI trigger -> `webgui_connections.hal`.

Plain passthrough, same shape as `HeaterWebguiMapper`'s own fan
binding — the operator/G-code writes `webgui.<id>`, the physical pin
is bound elsewhere (`FanHalMapper`). A `kind: "heater"` fan gets no
binding at all: `.agent/component/fan.md` — the HAL manages it, the
operator never does.
"""

from __future__ import annotations

from models.machineconfig.HardwareJsonModels import Fan


class FanWebguiMapper:
    """`net` line binding one `kind: "part"` fan onto `webgui.<id>`."""

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_lines(fan: Fan) -> list[str]:
        fan_id = fan.id
        return [
            f"# Fan: {fan_id}",
            f"net {fan_id}-SP <= webgui.{fan_id}",
            "",
        ]


__all__ = ["FanWebguiMapper"]

""":class:`HalFragment` -> the actual `machine.hal` text."""

from __future__ import annotations

import re

from models.machineconfig.HalFragmentModels import BASE_THREAD, HalFragment, SERVO_THREAD

_THREAD_ORDER = {BASE_THREAD: 0, SERVO_THREAD: 1}

#: Matches ``loadrt <component> names=<name>`` — the only shape a
#: mapper uses for a component that might be instantiated more than
#: once across the machine (`scale`, `conv_bit_float`, `PIDcontroller`,
#: `wcomp`, `comp`, `near`, `not`, ...). A load with a different or no
#: parameter (a motion/MCU driver's own `cfg=`/`step_type=`/
#: `SPI_clk_div=`, or a bare singleton like `estop_latch`) is only
#: ever emitted once per machine today and is left exactly as its
#: mapper wrote it.
_LOADRT_NAMES_RE = re.compile(r"^loadrt (\S+) names=(.+)$")


# @intent:INT-0336 :class:HalFragment -> the actual machine.hal text
def _merge_loadrt(lines: list[str]) -> list[str]:
    names_by_component: dict[str, list[str]] = {}
    for line in lines:
        match = _LOADRT_NAMES_RE.match(line)
        if match:
            names_by_component.setdefault(match.group(1), []).append(match.group(2))

    emitted: set[str] = set()
    merged: list[str] = []
    for line in lines:
        match = _LOADRT_NAMES_RE.match(line)
        if not match:
            merged.append(line)
            continue
        component = match.group(1)
        if component in emitted:
            continue
        emitted.add(component)
        merged.append(f"loadrt {component} names={','.join(names_by_component[component])}")
    return merged


# @intent:INT-0336 :class:HalFragment -> the actual machine.hal text
def render_hal(fragment: HalFragment) -> str:
    sections: list[str] = []

    if fragment.preload:
        sections.append("\n".join(fragment.preload))
    if fragment.loadrt:
        sections.append("\n".join(_merge_loadrt(fragment.loadrt)))
    if fragment.loadusr:
        sections.append("\n".join(fragment.loadusr))
    if fragment.addf:
        # A stable sort: entries tied on (thread, order) keep the
        # relative order their mapper emitted them in (e.g.
        # motion-command-handler before motion-controller).
        ordered = sorted(
            fragment.addf, key=lambda a: (_THREAD_ORDER.get(a.thread, 99), a.order)
        )
        sections.append("\n".join(f"addf {a.func} {a.thread}" for a in ordered))
    if fragment.setp:
        sections.append("\n".join(fragment.setp))
    if fragment.nets:
        sections.append("\n".join(fragment.nets))

    return "\n\n".join(sections) + "\n"


__all__ = ["render_hal"]

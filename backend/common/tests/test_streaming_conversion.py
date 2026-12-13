"""Parity and cleanup tests for streaming G-code merge, conversion, and uploads."""
from __future__ import annotations

import io
import math
import time
from pathlib import Path

from core.gcode_converter import convert, convert_file
from core.path_merge import iter_merged_lines, merge_short_moves
from domain_file_services.ProgramFileService import ProgramFileService


def _sample_program() -> str:
    lines = [
        "G28",
        "BED_MESH_CALIBRATE ADAPTIVE=1",
        "LINE_PURGE",
        "G90",
        "M83",
        "M104 S200",
        "M140 S60",
        "G1 Z0.2 F1200",
        "; printing object part_a",
        "G1 X10 Y10 E0.1 F1800",
    ]
    # Collinear short moves -> merged line
    for i in range(1, 10):
        lines.append(f"G1 X{10 + i * 0.5:.3f} Y10 E0.02")
    lines.append("")  # blank line inside/between moves
    # Circular arc -> merged G2/G3 arc
    cx, cy, r = 20.0, 20.0, 10.0
    lines.append(f"G1 X{cx + r:.4f} Y{cy:.4f} E0.1")
    for k in range(1, 12):
        ang = k * (math.pi / 24.0)
        lines.append(f"G1 X{cx + r * math.cos(ang):.4f} Y{cy + r * math.sin(ang):.4f} E0.05")
    # Modal move after arc
    lines.append("X35 Y35 E0.2")
    lines.extend([
        "; stop printing object part_a",
        "; printing object part_b",
        "G1 X50 Y50 E0.3 F2400",
        "G2 X55 Y50 I2.5 J0 E0.2",
        "; stop printing object part_b",
        "; " + "x" * 300,
    ])
    return "\n".join(lines) + "\n"


def test_iter_merged_lines_matches_merge_short_moves():
    source = _sample_program().splitlines()
    batch = merge_short_moves(source)
    expected = [
        (i + 1, batch.replace.get(i, line))
        for i, line in enumerate(source)
        if i not in batch.drop
    ]
    stats = [0]
    streamed = list(iter_merged_lines(source, stats=stats))
    assert streamed == expected
    assert stats[0] == batch.merged


def test_convert_file_matches_convert_byte_for_byte(tmp_path: Path):
    text = _sample_program()
    src = tmp_path / "sample.gcode"
    src.write_text(text, encoding="utf-8")

    for ve in (False, True):
        dst = tmp_path / f"sample_{ve}.ngc"
        expected = convert(text, velocity_extrusion=ve, bed=(0.0, 0.0, 220.0, 220.0))
        notes, count = convert_file(src, dst, velocity_extrusion=ve, bed=(0.0, 0.0, 220.0, 220.0))
        assert dst.read_text(encoding="utf-8") == expected.text
        assert count == len(expected.notes)
        assert notes == [str(n) for n in expected.notes[:50]]
        assert not any(p.name.endswith(".body") for p in tmp_path.iterdir())


def test_save_upload_stream_cleans_up_temp_files(tmp_path: Path, monkeypatch):
    import importlib

    module = importlib.import_module("domain_file_services.ProgramFileService")
    monkeypatch.setattr(module, "_CONVERSIONS", {})
    monkeypatch.setattr(ProgramFileService, "_machine_payload", staticmethod(lambda: None))
    service = ProgramFileService(tmp_path)

    # Plain .ngc streams directly without conversion
    raw_ngc = b"G0 X1\nM2\n"
    stored_ngc, size = service.save_upload_stream("direct.ngc", io.BytesIO(raw_ngc), background=True)
    assert stored_ngc == "direct.ngc" and size == len(raw_ngc)
    assert (tmp_path / "direct.ngc").read_bytes() == raw_ngc

    # .gcode streams to .src, converts in worker, removes .src and .part
    raw_gcode = _sample_program().encode("utf-8")
    stored, size = service.save_upload_stream("part.gcode", io.BytesIO(raw_gcode), background=True)
    assert stored == "part.ngc" and size == len(raw_gcode)
    deadline = time.monotonic() + 30
    while service.conversion_state(stored) and service.conversion_state(stored).get("error") is None \
            and time.monotonic() < deadline:
        time.sleep(0.02)
    assert service.conversion_state(stored) is None
    assert (tmp_path / "part.ngc").is_file()
    assert not any(p.name.endswith((".part", ".src", ".body")) for p in tmp_path.rglob("*"))

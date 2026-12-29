"""Marlin heater / fan M-codes: this machine's REMAP lines, and the
shared forwarder scripts in ``machine_config/m_codes/``."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from MachineConfigParser import MachineConfigParser
from services.machinetemplates.marlin_mcodes import MARLIN_USER_MCODES, USER_MCODE_REMAP

PRINTER = open("tests/fixtures/profiles/full_klipper.cfg").read()
M_CODES = Path(__file__).resolve().parents[3] / "machine_config" / "m_codes"


def test_marlin_codes_are_executable_user_mcodes():
    """LinuxCNC 2.9 cannot REMAP M100-M199: each Marlin code is a user
    M-code program, a copy of the thin forwarder script."""
    helper = (M_CODES / "M180").read_bytes()
    for name in (*MARLIN_USER_MCODES, "M180", "M181", "M182", "M183", "M184", "M185", "M186", "M187"):
        path = M_CODES / name
        assert path.is_file() and os.access(path, os.X_OK), name
        assert path.read_bytes() == helper, f"{name} is not the same script as M180"
    # a stub: the request is built by ui_backend.py, not by every copy
    stub = helper.decode()
    assert "import ui_backend" in stub and "ui_backend.forward_user_mcode(sys.argv)" in stub
    assert "urllib" not in stub and len(stub.splitlines()) < 15
    for gone in ("m104.ngc", "m106.ngc", "m107.ngc", "m109.ngc", "m140.ngc", "m190.ngc", "M150"):
        assert not (M_CODES / gone).exists(), gone
    assert "#<_ini[UI_HOME]X>" in (M_CODES / "g28.ngc").read_text()


def test_a_copy_in_the_operators_folder_finds_ui_backend(tmp_path):
    (tmp_path / "user").mkdir()
    shutil.copy(M_CODES / "ui_backend.py", tmp_path)
    own = shutil.copy(M_CODES / "M104", tmp_path / "user")
    result, err = _run_helper(tmp_path, own, "200.000000", "-1.000000")
    assert result["code"] == 0 and result["calls"][0][2]["code"] == "M104", err


def test_no_ini_remap_in_the_user_mcode_range():
    from services.machineconfig import AxisBuilder, AxisMappingPolicy
    from services.machinetemplates.ini_template_generator import render_ini_template

    axes = AxisBuilder(MachineConfigParser().parse_string(PRINTER), policy=AxisMappingPolicy.SPLIT_INTO_MULTIPLE_JOINTS).build()
    ini = render_ini_template("m", axes)
    assert not [line for line in ini.splitlines() if USER_MCODE_REMAP.match(line)]
    try:
        render_ini_template("m", axes, remaps=["REMAP=M106 modalgroup=10 argspec=pq ngc=m106"])
    except ValueError as exc:
        assert "M100-M199" in str(exc)
    else:
        raise AssertionError("a REMAP=M106 was written")


def _run_helper(tmp_path, name, *args, http_error=None):
    """Run a forwarder against a fake machine backend that records requests."""
    error_code = (
        f'raise urllib.error.HTTPError(req.full_url, {http_error[0]}, "err", {{}}, io.BytesIO({json.dumps({"detail": http_error[1]}).encode()!r}))'
        if http_error
        else "return Resp()"
    )
    script = f"""
import io, json, runpy, sys, urllib.error, urllib.request
calls = []
auth = []
timeouts = []
class Resp:
    def read(self): return b'{{"status": "ok"}}'
    def __enter__(self): return self
    def __exit__(self, *a): return False
def urlopen(req, timeout=0):
    calls.append([req.get_method(), req.full_url, json.loads(req.data)])
    auth.append(req.get_header("Authorization"))
    timeouts.append(timeout)
    {error_code}
urllib.request.urlopen = urlopen
sys.argv = [{str(M_CODES / name)!r}, *{list(args)!r}]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
except SystemExit as exc:
    print(json.dumps({{"code": exc.code, "calls": calls, "auth": auth, "timeouts": timeouts}}))
"""
    env = {**os.environ, "LINUXCNC_UI_MACHINE_TOKEN": "machine-secret"}
    out = subprocess.run([sys.executable, "-I", "-c", script], capture_output=True, text=True, env=env, cwd=tmp_path)
    result = json.loads(out.stdout.strip().splitlines()[-1])
    _run_helper.auth = result.pop("auth", [])
    _run_helper.timeouts = result.pop("timeouts", [])
    return result, out.stderr


def test_forwarder_posts_to_mcode_endpoint(tmp_path):
    result, err = _run_helper(tmp_path, "M104", "215", "-1")
    assert result == {
        "code": 0,
        "calls": [["POST", "http://127.0.0.1:8000/api/v1/mcode", {"code": "M104", "p": 215.0, "q": -1.0, "p_given": True}]],
    }, err
    assert _run_helper.timeouts == [10]


def test_forwarder_uses_long_timeout_for_wait_codes(tmp_path):
    for code in ("M109", "M181", "M190"):
        result, _ = _run_helper(tmp_path, code, "200", "0")
        assert result["code"] == 0
        assert _run_helper.timeouts == [1860], code


def test_forwarder_marks_omitted_p(tmp_path):
    result, _ = _run_helper(tmp_path, "M107")
    assert result["calls"] == [
        ["POST", "http://127.0.0.1:8000/api/v1/mcode", {"code": "M107", "p": 0.0, "q": 0.0, "p_given": False}]
    ]


def test_forwarder_sends_linuxcncs_credential(tmp_path):
    """Since logins an anonymous call is refused: the helper must send
    LINUXCNC_UI_MACHINE_TOKEN as Bearer."""
    result, _ = _run_helper(tmp_path, "M106", "0")
    assert result["code"] in (0, None)
    assert _run_helper.auth == ["Bearer machine-secret"]


def test_forwarder_surfaces_backend_error_detail(tmp_path):
    result, err = _run_helper(tmp_path, "M109", "200", "3", http_error=(400, "this machine has no extruder 3"))
    assert result["code"] == 1
    assert "M109: this machine has no extruder 3" in err


def _module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("ui_backend", M_CODES / "ui_backend.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_backend_client_for_other_programs(monkeypatch):
    """ui_backend.Backend: what a custom M-code / AMS step program calls."""
    import io
    import urllib.error

    ui_backend = _module()
    seen = []

    class Resp:
        def __init__(self, body):
            self.body = body

        def read(self):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout=0):
        seen.append((req.get_method(), req.full_url, req.data and json.loads(req.data),
                     req.get_header("Authorization"), timeout))
        if req.full_url.endswith("/refused"):
            raise urllib.error.HTTPError(req.full_url, 409, "Conflict", {}, io.BytesIO(b'{"detail": "E-stop"}'))
        if req.full_url.endswith("/down"):
            raise urllib.error.URLError("connection refused")
        return Resp(b'{"current_slot": 2}' if req.get_method() == "GET" else b"")

    monkeypatch.setattr(ui_backend.urllib.request, "urlopen", urlopen)
    api = ui_backend.Backend(token="t0k")
    assert api.get("/api/v1/ace") == {"current_slot": 2}
    assert api.post("/api/v1/ace/change", {"slot": 2}, timeout=900) is None
    api.mcode("m190", 60)
    assert seen == [
        ("GET", "http://127.0.0.1:8000/api/v1/ace", None, "Bearer t0k", 10.0),
        ("POST", "http://127.0.0.1:8000/api/v1/ace/change", {"slot": 2}, "Bearer t0k", 900),
        ("POST", "http://127.0.0.1:8000/api/v1/mcode", {"code": "M190", "p": 60.0, "q": 0.0, "p_given": True},
         "Bearer t0k", 1860.0),
    ]
    for path, text in (("/refused", "E-stop"), ("/down", "did not take it")):
        try:
            api.post(path)
        except ui_backend.BackendError as exc:
            assert text in str(exc)
        else:
            raise AssertionError(path)
    monkeypatch.setenv("LINUXCNC_UI_MACHINE_TOKEN", "env-token")
    assert ui_backend.Backend().token == "env-token"

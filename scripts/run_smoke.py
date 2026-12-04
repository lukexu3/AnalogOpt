"""Run the Phase 0 LTspice circuit and verify measurements against Ohm's law."""

import argparse
import configparser
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]


def startup_settings():
    """Read the user's completed setup without modifying their global settings."""
    source = Path(os.environ.get("APPDATA", "")) / "LTspice.ini"
    settings = configparser.ConfigParser(interpolation=None)
    settings.optionxform = str
    if source.is_file():
        settings.read_string(read_log(source))
    if not settings.has_option("Options", "CaptureAnalytics"):
        raise RuntimeError("LTspice startup confirmation is not saved. Open LTspice "
                           "manually, confirm the anonymous usage data choice, close "
                           "LTspice, then rerun. No batch process was launched.")
    # Use the existing setup and library paths; save any updates in the run directory.
    settings["Options"]["UseRawTempDir"] = "false"
    return settings


def visible_dialogs(process_id):
    """Inspect owned Windows dialog text; never click or confirm user choices."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user32.EnumChildWindows.argtypes = [wintypes.HWND, callback_type, wintypes.LPARAM]
    dialogs = []

    @callback_type
    def inspect(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        class_name = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_name, len(class_name))
        if owner.value == process_id and user32.IsWindowVisible(hwnd) and class_name.value == "#32770":
            texts = []

            @callback_type
            def collect(child, _):
                text = ctypes.create_unicode_buffer(2048)
                user32.GetWindowTextW(child, text, len(text))
                if text.value:
                    texts.append(text.value)
                return True

            collect(hwnd, 0)
            user32.EnumChildWindows(hwnd, collect, 0)
            description = " | ".join(texts) or "Untitled LTspice dialog"
            # Library extraction is an automatic progress window, not a consent dialog.
            if not (len(texts) == 2 and texts[0] == "Dialog" and
                    texts[1] in ("Installing library files....", "Installing example files....")):
                dialogs.append(description)
        return True

    user32.EnumWindows(inspect, 0)
    return dialogs


def find_ltspice(explicit):
    """Explicit paths take precedence; never silently replace an invalid path."""
    specified = explicit or os.environ.get("LTSPICE_EXE")
    if specified:
        executable = Path(specified).expanduser().resolve()
        if not executable.is_file():
            raise FileNotFoundError("LTspice executable does not exist: " + str(executable))
        return executable
    candidates = [shutil.which("LTspice.exe")]
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base:
            candidates.extend(str(Path(base) / suffix) for suffix in (
                "ADI/LTspice/LTspice.exe", "LTC/LTspiceXVII/XVIIx64.exe",
                "LTC/LTspiceXVII/XVIIx86.exe"))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate).resolve()
    raise FileNotFoundError("LTspice not found. Supply --ltspice or set LTSPICE_EXE.")


def read_log(path):
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    if b"\x00" in data:
        return data.decode("utf-16-le")
    return data.decode("utf-8-sig", errors="replace")


def extract_measurement(log, name):
    # Matches LTspice's .meas line, e.g. node_voltage: V(out)=5 at 0.001.
    number = r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"
    matches = re.findall(r"^\s*" + re.escape(name) + r":\s*[^=\r\n]*=\s*"
                         + number + r"(?=\s|$)", log, re.IGNORECASE | re.MULTILINE)
    if len(matches) != 1:
        raise ValueError("Expected one numeric measurement for " + name + "; found "
                         + str(len(matches)))
    value = float(matches[0])
    if not math.isfinite(value):
        raise ValueError("Non-finite measurement: " + name)
    return value


def run(executable, timeout):
    settings = startup_settings()
    output_root = ROOT / "outputs"
    output_root.mkdir(exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir = Path(tempfile.mkdtemp(prefix="smoke_" + timestamp + "_", dir=output_root))
    netlist = run_dir / "resistor_dc.cir"
    shutil.copyfile(ROOT / "circuits" / netlist.name, netlist)
    settings["Options"]["WorkingDirectory"] = str(run_dir)
    with (run_dir / "LTspice.ini").open("w", encoding="utf-8") as handle:
        settings.write(handle, space_around_delimiters=False)
    environment = os.environ.copy()
    (run_dir / "temp").mkdir()
    environment["TEMP"] = environment["TMP"] = str(run_dir / "temp")
    # Keep LTspice settings and generated files inside this workspace.
    command = [str(executable), "-b", str(netlist), "-ini", str(run_dir / "LTspice.ini")]
    print("Run directory: " + str(run_dir), flush=True)
    print("Command: " + subprocess.list2cmdline(command), flush=True)
    started = time.monotonic()
    failure = None
    with (run_dir / "stdout.txt").open("wb") as stdout, (run_dir / "stderr.txt").open("wb") as stderr:
        with subprocess.Popen(command, cwd=run_dir, stdout=stdout, stderr=stderr, env=environment,
                              creationflags=subprocess.CREATE_NO_WINDOW) as process:
            while process.poll() is None:
                dialogs = visible_dialogs(process.pid)
                if dialogs:
                    failure = "LTspice needs manual interaction: " + " ; ".join(dialogs)
                elif time.monotonic() - started >= timeout:
                    failure = "LTspice timed out after {} seconds".format(timeout)
                if failure:
                    process.kill()
                    break
                time.sleep(0.2)
            return_code = process.wait()
    diagnostics = {"command": command, "working_directory": str(run_dir),
                   "process_id": process.pid, "return_code": return_code,
                   "elapsed_seconds": time.monotonic() - started, "failure": failure,
                   "environment_paths": {name: environment[name] for name in
                                         ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP")},
                   "files": sorted(path.name for path in run_dir.iterdir())}
    (run_dir / "execution.json").write_text(json.dumps(diagnostics, indent=2) + "\n", encoding="utf-8")
    if failure:
        raise RuntimeError(failure + "; process stopped; inspect " + str(run_dir))
    log_path = netlist.with_suffix(".log")
    if return_code != 0:
        raise RuntimeError("LTspice exited with code " + str(return_code)
                           + "; inspect " + str(run_dir))
    if not log_path.is_file():
        raise FileNotFoundError("LTspice did not generate the expected log: " + str(log_path))
    log = read_log(log_path)
    measured = {"node_voltage_V": extract_measurement(log, "node_voltage"),
                "resistor_current_A": extract_measurement(log, "resistor_current")}
    expected = {"node_voltage_V": 5.0, "resistor_current_A": 0.005}
    for name, value in measured.items():
        if not math.isclose(value, expected[name], rel_tol=1e-6, abs_tol=1e-9):
            raise ValueError("Verification failed for {}: measured {}, expected {}"
                             .format(name, value, expected[name]))
    result = {"verified": True, "measurements": measured, "expected": expected,
              "relative_tolerance": 1e-6, "absolute_tolerance": 1e-9,
              "ltspice_executable": str(executable), "command": command,
              "return_code": return_code, "python_version": sys.version,
              "completed_at_utc": datetime.now(timezone.utc).isoformat(),
              "source_log": str(log_path)}
    result["errors"] = {name: {"absolute": abs(value - expected[name]),
                               "relative": abs(value - expected[name]) / abs(expected[name])}
                        for name, value in measured.items()}
    (run_dir / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print("Verified: V(out) = {:.9g} V; I(R1) = {:.9g} A".format(
        measured["node_voltage_V"], measured["resistor_current_A"]))
    print("Result: " + str(run_dir / "result.json"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ltspice", help="Path to the installed LTspice executable")
    parser.add_argument("--timeout", type=float, default=60, help="Timeout in seconds (default: 60)")
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be a positive finite number")
    try:
        if os.name != "nt":
            raise RuntimeError("Phase 0 requires Windows LTspice.")
        run(find_ltspice(args.ltspice), args.timeout)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print("ERROR: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

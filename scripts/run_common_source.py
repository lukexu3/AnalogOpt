"""Run Phase 1A .op with the existing Windows LTspice installation."""

import argparse
import configparser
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

from run_smoke import ROOT, find_ltspice, read_log, startup_settings, visible_dialogs


def parse_op_raw(path):
    """Read one real operating point from LTspice's -ascii raw format."""
    text = read_log(path)
    if "Binary:" in text or "Values:" not in text:
        raise ValueError("Expected an ASCII raw file; check the -ascii option.")
    header, values = text.split("Values:", 1)
    if not re.search(r"^Plotname:\s*Operating Point\s*$", header, re.MULTILINE):
        raise ValueError("Raw file is not an Operating Point analysis.")
    if not re.search(r"^Flags:\s*real\s*$", header, re.MULTILINE):
        raise ValueError("Expected real operating-point values.")
    point_count = re.search(r"^No\. Points:\s*(\d+)", header, re.MULTILINE)
    variable_count = re.search(r"^No\. Variables:\s*(\d+)", header, re.MULTILINE)
    if not point_count or int(point_count[1]) != 1 or not variable_count:
        raise ValueError("Expected exactly one operating point and a variable count.")
    variables = re.findall(r"^\s*(\d+)\s+(\S+)\s+(\S+)\s*$",
                           header.split("Variables:", 1)[1], re.MULTILINE)
    count = int(variable_count[1])
    if len(variables) != count or [int(v[0]) for v in variables] != list(range(count)):
        raise ValueError("Invalid raw variable table.")
    fields = values.split()
    if len(fields) != count + 1 or fields[0] != "0":
        raise ValueError("Invalid single-point raw value block.")
    numbers = [float(field) for field in fields[1:]]
    if not all(math.isfinite(number) for number in numbers):
        raise ValueError("Non-finite operating-point value.")
    result = {variable[1].lower(): number for variable, number in zip(variables, numbers)}
    if len(result) != count:
        raise ValueError("Duplicate raw variable name.")
    return result


def circuit_parameters(netlist):
    text = netlist.read_text(encoding="utf-8")
    declaration = re.search(r"^\.param\s+(.+)$", text, re.MULTILINE)
    if not declaration:
        raise ValueError("Missing circuit parameter declaration.")
    parameters = {name: float(value) for name, value in
                  re.findall(r"(\w+)=([\d.eE+-]+)", declaration[1])}
    required = {"VDD", "VBIAS", "RD", "VTO", "KP", "LAMBDA", "W", "L"}
    if set(parameters) != required or not all(math.isfinite(v) for v in parameters.values()):
        raise ValueError("Invalid circuit parameter declaration.")
    if any(parameters[name] <= 0 for name in ("VDD", "RD", "KP", "W", "L")):
        raise ValueError("Supply, resistance, KP and geometry must be positive.")
    if parameters["LAMBDA"] < 0:
        raise ValueError("This demonstration requires nonnegative LAMBDA.")
    model = ".model NMOS_GENERIC NMOS (LEVEL=1 VTO={VTO} KP={KP} LAMBDA={LAMBDA} GAMMA=0)"
    if model not in text or "M1 d g s s NMOS_GENERIC W={W} L={L}" not in text or ".temp 27" not in text:
        raise ValueError("Region verification requires the documented Level-1 model, body tie and temperature.")
    return parameters


def evaluate(values, parameters):
    # Id(M1) is LTspice's drain current, positive into the drain terminal.
    vd, vg, vs, drain_current = (values[name] for name in ("v(d)", "v(g)", "v(s)", "id(m1)"))
    measurements = {"VGS_V": vg - vs, "VDS_V": vd - vs, "ID_A": drain_current,
                    "VD_V": vd, "VG_V": vg, "VS_V": vs}
    overdrive = measurements["VGS_V"] - parameters["VTO"]
    margin = measurements["VDS_V"] - overdrive
    if measurements["VDS_V"] < 0:
        region = "unsupported_reverse_bias"
    elif overdrive <= 0:
        region = "cutoff"
    elif margin >= 0:
        region = "saturation"
    else:
        region = "triode"
    load_current = (values["v(supply)"] - vd) / parameters["RD"]
    predicted_id = (0.5 * parameters["KP"] * parameters["W"] / parameters["L"]
                    * overdrive**2 * (1 + parameters["LAMBDA"] * measurements["VDS_V"]))
    close = lambda a, b: math.isclose(a, b, rel_tol=1e-5, abs_tol=1e-9)
    checks = {"supply_voltage": close(values["v(supply)"], parameters["VDD"]),
              "gate_bias": close(vg, parameters["VBIAS"]), "source_grounded": close(vs, 0),
              "positive_drain_current": drain_current > 0,
              "drain_between_rails": 0 < vd < parameters["VDD"],
              "load_kcl": close(drain_current, load_current),
              "level1_saturation_current": region == "saturation" and close(drain_current, predicted_id),
              "saturation": region == "saturation"}
    return {"measurements": measurements,
            "region": {"classification": region, "threshold_V": parameters["VTO"],
                       "overdrive_V": overdrive, "saturation_margin_V": margin,
                       "basis": "VGS > VTO and VDS >= VGS - VTO; Level 1, GAMMA=0, body tied to source, 27 C"},
            "cross_checks": {"load_current_A": load_current,
                             "load_current_error_A": abs(drain_current - load_current),
                             "saturation_equation_current_A": predicted_id if region == "saturation" else None},
            "checks": checks, "verified": all(checks.values())}


def run(executable, timeout):
    # Read only relevant LTspice settings; never persist recent-file lists or UUIDs.
    original = startup_settings()
    parameters = circuit_parameters(ROOT / "circuits" / "common_source_op.cir")
    output = ROOT / "outputs"
    output.mkdir(exist_ok=True)
    prefix = "common_source_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_"
    run_dir = Path(tempfile.mkdtemp(prefix=prefix, dir=output))
    netlist = run_dir / "common_source_op.cir"
    shutil.copyfile(ROOT / "circuits" / netlist.name, netlist)
    settings = configparser.ConfigParser(interpolation=None)
    settings.optionxform = str
    settings["Options"] = {"CaptureAnalytics": "false", "UseRawTempDir": "false",
                           "LastWebUpdateTime": str(int(time.time())),
                           "WorkingDirectory": str(run_dir),
                           "UserCmpDir": str(run_dir / "user_files")}
    for name in ("LastRunVersion", "HighestRunVersion"):
        if original.has_option("Options", name):
            settings["Options"][name] = original["Options"][name]
    with (run_dir / "LTspice.ini").open("w", encoding="utf-8") as handle:
        settings.write(handle, space_around_delimiters=False)
    environment = os.environ.copy()
    (run_dir / "temp").mkdir()
    environment["TEMP"] = environment["TMP"] = str(run_dir / "temp")
    command = [str(executable), "-b", "-ascii", str(netlist), "-ini", str(run_dir / "LTspice.ini")]
    print("Run directory: " + str(run_dir), flush=True)
    print("Command: " + subprocess.list2cmdline(command), flush=True)
    started, failure = time.monotonic(), None
    with (run_dir / "stdout.txt").open("wb") as stdout, (run_dir / "stderr.txt").open("wb") as stderr:
        with subprocess.Popen(command, cwd=run_dir, env=environment, stdout=stdout, stderr=stderr,
                              creationflags=subprocess.CREATE_NO_WINDOW) as process:
            while process.poll() is None:
                dialogs = visible_dialogs(process.pid)
                if dialogs:
                    failure = "LTspice requires manual interaction: " + " ; ".join(dialogs)
                elif time.monotonic() - started >= timeout:
                    failure = "LTspice timed out after {} seconds".format(timeout)
                if failure:
                    process.kill()
                    break
                time.sleep(0.2)
            code = process.wait()
    execution = {"command": command, "working_directory": str(run_dir), "return_code": code,
                 "elapsed_seconds": time.monotonic() - started, "failure": failure}
    (run_dir / "execution.json").write_text(json.dumps(execution, indent=2) + "\n", encoding="utf-8")
    if failure or code:
        raise RuntimeError((failure or "LTspice exit code {}".format(code)) + "; inspect " + str(run_dir))
    raw_path, log_path = netlist.with_suffix(".raw"), netlist.with_suffix(".log")
    if not raw_path.is_file() or not log_path.is_file():
        raise RuntimeError("Missing .op raw or log output; inspect " + str(run_dir))
    result = evaluate(parse_op_raw(raw_path), parameters)
    result.update({"analysis": ".op", "parameters": parameters, "model": "LTspice generic NMOS, LEVEL=1",
                   "temperature_C": 27, "source_raw": str(raw_path), "source_log": str(log_path),
                   "execution": execution, "completed_at_utc": datetime.now(timezone.utc).isoformat()})
    (run_dir / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["measurements"], indent=2))
    print("Region: " + result["region"]["classification"])
    print("Result: " + str(run_dir / "result.json"))
    if not result["verified"]:
        raise ValueError("Operating-point checks failed: " + str(result["checks"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ltspice", help="Path to the existing LTspice executable")
    parser.add_argument("--timeout", type=float, default=60)
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be positive and finite")
    try:
        if os.name != "nt":
            raise RuntimeError("Windows LTspice is required.")
        run(find_ltspice(args.ltspice), args.timeout)
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        print("ERROR: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

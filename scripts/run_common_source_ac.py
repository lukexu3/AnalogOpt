"""Phase 1B: fixed common-source topology, optional declared capacitances, no optimizer."""

import argparse
import configparser
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from ac_analysis import extract_response, parse_ac_raw
from run_common_source import circuit_parameters, evaluate, parse_op_raw
from run_smoke import ROOT, find_ltspice, startup_settings, visible_dialogs


def build_variant(source, caps, ac=None):
    if len(re.findall(r"^\.op\s*$", source, re.M)) != 1 or len(re.findall(r"^\.end\s*$", source, re.M)) != 1:
        raise ValueError("Expected the canonical single .op circuit")
    additions = ["* Optional fixed external capacitances; values are not inferred from a fabrication process."]
    for name, nodes in (("cgs", "g s"), ("cgd", "g d"), ("cdb", "d s")):
        if caps[name] > 0:
            additions.append("C_{} {} {:.17g}".format(name, nodes, caps[name]))
    text = re.sub(r"^\.op\s*$", "\n".join(additions) + "\n.op", source, flags=re.M)
    if ac:
        if source.count("VGATE g 0 DC {VBIAS}") != 1:
            raise ValueError("Expected the canonical ideal gate bias source")
        text = text.replace("VGATE g 0 DC {VBIAS}", "VGATE g 0 DC {VBIAS} AC 1")
        text = re.sub(r"^\.op\s*$", ".ac dec {} {:.17g} {:.17g}".format(*ac), text, flags=re.M)
    return text


def launch(executable, directory, text, timeout, original, *, local_appdata=None):
    directory.mkdir()
    netlist = directory / "circuit.cir"
    netlist.write_text(text, encoding="utf-8")
    settings = configparser.ConfigParser(interpolation=None)
    settings.optionxform = str
    settings["Options"] = {"CaptureAnalytics": "false", "UseRawTempDir": "false",
                           "LastWebUpdateTime": str(int(time.time())), "WorkingDirectory": str(directory),
                           "UserCmpDir": str(directory / "user_files")}
    for name in ("LastRunVersion", "HighestRunVersion"):
        if original.has_option("Options", name):
            settings["Options"][name] = original["Options"][name]
    with (directory / "LTspice.ini").open("w", encoding="utf-8") as handle:
        settings.write(handle, space_around_delimiters=False)
    (directory / "temp").mkdir()
    env = os.environ.copy()
    env["TEMP"] = env["TMP"] = str(directory / "temp")
    # Optional per-child correction only; never change the parent or system environment.
    environment_adjustment = None
    if local_appdata is not None:
        local_appdata = Path(local_appdata).resolve()
        if not (local_appdata / "LTspice/lib").is_dir():
            raise ValueError("Explicit LOCALAPPDATA has no existing LTspice/lib directory")
        environment_adjustment = {"LOCALAPPDATA_before": env.get("LOCALAPPDATA"),
                                  "LOCALAPPDATA_child": str(local_appdata)}
        env["LOCALAPPDATA"] = str(local_appdata)
    command = [str(executable), "-b", "-ascii", str(netlist), "-ini", str(directory / "LTspice.ini")]
    failure, started = None, time.monotonic()
    process, code, process_started, error = None, None, False, None
    cleanup_errors = []
    print("Running: " + directory.name, flush=True)
    try:
        with (directory / "stdout.txt").open("wb") as stdout, (directory / "stderr.txt").open("wb") as stderr:
            try:
                # An interruption inside Popen has an unknown outcome until it returns.
                process_started = None
                try:
                    process = subprocess.Popen(command, cwd=directory, env=env, stdout=stdout, stderr=stderr,
                                               creationflags=subprocess.CREATE_NO_WINDOW)
                except OSError:
                    process_started = False
                    raise
                process_started = True
                while process.poll() is None:
                    dialogs = visible_dialogs(process.pid)
                    if dialogs:
                        raise RuntimeError("Manual interaction required: " + " ; ".join(dialogs))
                    if time.monotonic() - started >= timeout:
                        raise RuntimeError("Timeout after {} seconds".format(timeout))
                    time.sleep(0.2)
                code = process.wait(timeout=5)
            finally:
                # No Popen context-manager implicit unbounded wait on exceptional exit.
                if process is not None and code is None:
                    try:
                        process.kill()
                    except BaseException as cleanup_error:
                        cleanup_errors.append("kill: {}: {}".format(type(cleanup_error).__name__, cleanup_error))
                    try:
                        code = process.wait(timeout=5)
                    except BaseException as cleanup_error:
                        cleanup_errors.append("wait: {}: {}".format(type(cleanup_error).__name__, cleanup_error))
    except BaseException as caught:
        error = caught
        failure = "{}: {}".format(type(caught).__name__, caught)
    if not failure and (code != 0 or not netlist.with_suffix(".raw").is_file()
                        or not netlist.with_suffix(".log").is_file()):
        failure = "Simulator failure/missing output, exit {}".format(code)
    execution = {"command": command, "return_code": code, "failure": failure,
                 "process_started": process_started,
                 "process_terminated": code is not None,
                 "cleanup_errors": cleanup_errors,
                 "elapsed_seconds": time.monotonic() - started,
                 "files": sorted(path.name for path in directory.iterdir())}
    if environment_adjustment is not None:
        execution["environment_adjustment"] = environment_adjustment
    try:
        (directory / "execution.json").write_text(json.dumps(execution, indent=2) + "\n", encoding="utf-8")
    except OSError as write_error:
        if error is not None:
            error.add_note("Execution metadata write failed: " + str(write_error))
            raise error from write_error
        raise
    if error is not None:
        raise error
    if failure:
        raise RuntimeError(failure + "; inspect " + str(directory))
    return netlist.with_suffix(".raw")


def dc_comparison(reference, candidate):
    return {name: {"baseline": value, "candidate": candidate[name],
                   "absolute_difference": abs(value - candidate[name]),
                   "unchanged": math.isclose(value, candidate[name], rel_tol=1e-7,
                                             abs_tol=1e-12 if name == "ID_A" else 1e-9)}
            for name, value in reference.items()}


def supply_power(values):
    voltage, current = values["v(supply)"], values["i(vdd)"]
    return {"supply_voltage_V": voltage, "supply_current_into_positive_terminal_A": current,
            "supply_power_delivered_W": -voltage * current,
            "definition": "-V(supply)*I(VDD); includes RD and NMOS; excludes external bias-generator overhead"}


def analytical_check(response, dc, parameters, caps):
    overdrive = dc["VGS_V"] - parameters["VTO"]
    beta = parameters["KP"] * parameters["W"] / parameters["L"]
    gm = beta * overdrive * (1 + parameters["LAMBDA"] * dc["VDS_V"])
    gds = 0.5 * beta * overdrive**2 * parameters["LAMBDA"]
    g = 1 / parameters["RD"] + gds
    errors, agrees = [], True
    for row in response["samples"]:
        s = 2j * math.pi * row["frequency_Hz"]
        expected = (-gm + s * caps["cgd"]) / (g + s * (caps["cgd"] + caps["cdb"]))
        measured = complex(row["gain_real"], row["gain_imag"])
        error = abs(measured - expected)
        errors.append(error)
        agrees = agrees and error <= 1e-7 + 1e-4 * abs(expected)
    return {"formula": "H(s)=(-gm+s*Cgd)/(1/RD+gds+s*(Cgd+Cdb)); ideal gate drive",
            "gm_S": gm, "gds_S": gds, "predicted_low_frequency_gain_V_per_V": -gm / g,
            "maximum_complex_absolute_error": max(errors), "agrees": agrees,
            "note": "Analytical cross-check for the declared simplified circuit, not an independent device model"}


def run(args):
    executable = find_ltspice(args.ltspice)
    original = startup_settings()
    source_path = ROOT / "circuits" / "common_source_op.cir"
    source = source_path.read_text(encoding="utf-8")
    parameters = circuit_parameters(source_path)
    caps = {name: getattr(args, name) for name in ("cgs", "cgd", "cdb")}
    output = ROOT / "outputs"
    output.mkdir(exist_ok=True)
    prefix = "phase1b_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_"
    directory = Path(tempfile.mkdtemp(prefix=prefix, dir=output))
    print("Run directory: " + str(directory), flush=True)
    request = {"capacitances_F": caps, "capacitance_note": args.capacitance_note or "Disabled: all external capacitances zero",
               "sweep": {"points_per_decade": args.points_per_decade, "start_Hz": args.f_start, "stop_Hz": args.f_stop},
               "source_netlist": str(source_path), "source_sha256": hashlib.sha256(source.encode()).hexdigest()}
    (directory / "request.json").write_text(json.dumps(request, indent=2) + "\n", encoding="utf-8")
    baseline_raw = launch(executable, directory / "baseline_op", source, args.timeout, original)
    variant = build_variant(source, caps)
    candidate_raw = launch(executable, directory / "variant_op", variant, args.timeout, original)
    baseline_values, candidate_values = parse_op_raw(baseline_raw), parse_op_raw(candidate_raw)
    baseline, candidate = evaluate(baseline_values, parameters), evaluate(candidate_values, parameters)
    regression = dc_comparison(baseline["measurements"], candidate["measurements"])
    power = supply_power(candidate_values)
    dc_valid = baseline["verified"] and candidate["verified"] and all(row["unchanged"] for row in regression.values())
    # Store DC diagnostics even if AC should not proceed on an invalid operating point.
    dc_result = {"baseline": baseline, "candidate": candidate, "regression": regression, "power": power, "verified": dc_valid}
    (directory / "dc.json").write_text(json.dumps(dc_result, indent=2) + "\n", encoding="utf-8")
    if not dc_valid or power["supply_power_delivered_W"] <= 0:
        raise ValueError("DC validity/regression/power check failed; inspect " + str(directory))
    ac_raw = launch(executable, directory / "ac", build_variant(source, caps,
                    (args.points_per_decade, args.f_start, args.f_stop)), args.timeout, original)
    response = extract_response(parse_ac_raw(ac_raw))
    cross_check = analytical_check(response, candidate["measurements"], parameters, caps)
    result = {"verified": dc_valid and cross_check["agrees"] and response["reference"]["valid"],
              "configuration": request, "model_parameters": parameters, "dc": dc_result,
              "ac": response, "analytical_cross_check": cross_check,
              "source_raw": str(ac_raw), "completed_at_utc": datetime.now(timezone.utc).isoformat(),
              "limitations": ["External capacitances are fixed, user-declared approximations, not process-derived",
                              "Ideal gate drive: Cgs loads source current but does not create an input-voltage pole",
                              "Small-signal results do not establish large-signal linearity or region validity over a swing",
                              "No real-device bandwidth prediction; cutoff may be absent from the sweep"]}
    (directory / "result.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({"dc": candidate["measurements"], "power": power, "reference": response["reference"],
                      "cutoff": response["cutoff"], "verified": result["verified"]}, indent=2))
    print("Result: " + str(directory / "result.json"))
    if not result["verified"]:
        raise ValueError("AC reference/model cross-check failed; inspect result.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ltspice")
    for name in ("cgs", "cgd", "cdb"):
        parser.add_argument("--" + name, type=float, default=0, help="Fixed capacitance in farads; default 0 (disabled)")
    parser.add_argument("--capacitance-note", help="Required provenance or explicitly hypothetical label for nonzero capacitors")
    parser.add_argument("--f-start", type=float, default=1)
    parser.add_argument("--f-stop", type=float, default=1e10)
    parser.add_argument("--points-per-decade", type=int, default=80)
    parser.add_argument("--timeout", type=float, default=60, help="Per simulation timeout; no automatic retries")
    args = parser.parse_args()
    numbers = (args.cgs, args.cgd, args.cdb, args.f_start, args.f_stop, args.timeout)
    if not all(math.isfinite(value) for value in numbers):
        parser.error("All numerical options must be finite")
    if min(args.cgs, args.cgd, args.cdb) < 0:
        parser.error("Capacitances must be nonnegative")
    if any((args.cgs, args.cgd, args.cdb)) and not (args.capacitance_note or "").strip():
        parser.error("Nonzero capacitances require --capacitance-note; no physical values are silently assumed")
    if args.f_start <= 0 or args.f_stop <= args.f_start or args.points_per_decade < 2 or args.timeout <= 0:
        parser.error("Invalid positive sweep bounds, resolution or timeout")
    try:
        if os.name != "nt":
            raise RuntimeError("Windows LTspice is required")
        run(args)
    except (OSError, ValueError, KeyError, RuntimeError, OverflowError) as error:
        print("ERROR: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

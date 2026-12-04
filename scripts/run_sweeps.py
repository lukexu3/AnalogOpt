"""Phase 2A independent RD/VBIAS sweeps. No optimizer and no third-party dependencies."""

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import tempfile

from ac_analysis import extract_response, parse_ac_raw
from run_common_source import circuit_parameters, evaluate, parse_op_raw
from run_common_source_ac import analytical_check, build_variant, dc_comparison, launch, supply_power
from run_smoke import ROOT, find_ltspice, startup_settings
from sweep_plots import write_plots


DEFAULT_RD = [500, 1000, 2000, 4000, 6000, 7500, 8000, 10000]
DEFAULT_VBIAS = [0.8, 1.0, 1.2, 1.5, 2.0, 2.5, 2.75, 3.0]
BASELINE_FILES = {
    "zero": "outputs/phase1b_20261014T203418Z_1ed5fhh0/result.json",
    "illustrative": "outputs/phase1b_20261014T203425Z_pdo9bi8e/result.json",
}


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def parameterize(source, overrides):
    """Replace only numeric RD/VBIAS declarations, never inject SPICE expressions."""
    if set(overrides) - {"RD", "VBIAS"}:
        raise ValueError("Only RD and VBIAS may change")
    for name, value in overrides.items():
        if not math.isfinite(value) or value < 0 or (name == "RD" and value == 0):
            raise ValueError("RD must be positive; VBIAS must be nonnegative; both finite")
    lines = source.splitlines(keepends=True)
    declarations = [i for i, line in enumerate(lines) if re.match(r"^\.param\s", line)]
    if len(declarations) != 1:
        raise ValueError("Expected one canonical .param declaration")
    index = declarations[0]
    for name, value in overrides.items():
        pattern = r"(?<!\S)" + name + r"=([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)(?=\s|$)"
        lines[index], count = re.subn(pattern, name + "={:.17g}".format(value), lines[index])
        if count != 1:
            raise ValueError("Missing/duplicate numeric declaration: " + name)
    return "".join(lines)


def measure_point(directory, source, parameters, caps, sweep, executable, original, timeout, executor=launch):
    """Retain diagnostic AC for invalid regions, but never call such points valid."""
    directory.mkdir()
    row = {"RD_ohm": parameters["RD"], "VBIAS_V": parameters["VBIAS"],
           "status": "measurement_failed", "reason": "", "region": None,
           "gain_real_V_per_V": None, "gain_imag_V_per_V": None, "gain_magnitude_V_per_V": None,
           "gain_dB": None, "gain_phase_deg": None, "bandwidth_Hz": None,
           "bandwidth_status": "not_measured", "power_W": None,
           "VG_V": None, "VD_V": None, "VS_V": None, "VGS_V": None, "VDS_V": None, "ID_A": None,
           "VTO_V": parameters["VTO"], "saturation_margin_V": None,
           "result_directory": str(directory)}
    detail = {"parameters": parameters, "capacitances_F": caps}
    stage = "simulation"
    try:
        variant = build_variant(source, caps)
        raw = executor(executable, directory / "op", variant, timeout, original)
        stage = "measurement"
        values = parse_op_raw(raw)
        dc = evaluate(values, parameters)
        detail["dc"] = dc
        row.update(dc["measurements"])
        row["region"] = dc["region"]["classification"]
        row["saturation_margin_V"] = dc["region"]["saturation_margin_V"]
        power = supply_power(values)
        row["power_W"] = power["supply_power_delivered_W"]
        detail["power"] = power
        write_json(directory / "dc.json", detail)
        stage = "simulation"
        ac_raw = executor(executable, directory / "ac", build_variant(source, caps, sweep), timeout, original)
        stage = "measurement"
        response = extract_response(parse_ac_raw(ac_raw))
        detail["ac"] = response
        first = response["samples"][0]
        row.update({"reference_frequency_Hz": first["frequency_Hz"],
                    "gain_real_V_per_V": first["gain_real"], "gain_imag_V_per_V": first["gain_imag"],
                    "gain_magnitude_V_per_V": first["magnitude_V_per_V"], "gain_dB": first["magnitude_dB"],
                    "gain_phase_deg": first["phase_deg"], "bandwidth_Hz": response["cutoff"]["upper_3dB_Hz"],
                    "bandwidth_status": response["cutoff"]["status"]})
        # Check the actual bias used by LTspice's AC solver, not just a separate .op run.
        ac_dc = evaluate(parse_op_raw(ac_raw.with_suffix(".op.raw")), parameters)
        detail["ac_bias_comparison"] = dc_comparison(dc["measurements"], ac_dc["measurements"])
        bias_matches = all(item["unchanged"] for item in detail["ac_bias_comparison"].values())
        reasons = []
        if row["region"] != "saturation":
            reasons.append("Outside intended saturation region: " + row["region"])
        if not dc["verified"]:
            reasons.append("DC checks failed: " + ", ".join(k for k, v in dc["checks"].items() if not v))
        if not bias_matches:
            reasons.append("AC solver bias differs from standalone .op")
        if not response["reference"]["valid"]:
            reasons.append("Low-frequency reference unavailable")
        if row["power_W"] < 0:
            reasons.append("Unexpected negative delivered supply power")
        if row["region"] == "saturation":
            check = analytical_check(response, dc["measurements"], parameters, caps)
            detail["analytical_cross_check"] = check
            if not check["agrees"]:
                reasons.append("AC analytical cross-check failed")
        row["status"] = ("invalid_region" if row["region"] != "saturation" else
                         "measurement_failed" if reasons else "valid")
        row["reason"] = "; ".join(reasons)
    except (OSError, ValueError, KeyError, RuntimeError, OverflowError) as error:
        row["status"] = "simulation_failed" if stage == "simulation" else "measurement_failed"
        row["reason"] = str(error)
    detail["summary"] = row
    write_json(directory / "result.json", detail)
    return row


def execute_sweeps(source, base_parameters, rd_values, bias_values, root, evaluator):
    rows = []
    for variable, values in (("RD", rd_values), ("VBIAS", bias_values)):
        for index, value in enumerate(values):
            params = dict(base_parameters, **{variable: value})
            text = parameterize(source, {variable: value})
            row = evaluator(root / (variable.lower() + "_{:03d}".format(index)), text, params)
            row["sweep_variable"] = variable
            rows.append(row)
            print("{}={}: {} ({})".format(variable, value, row["status"], row.get("reason", "")), flush=True)
            # Checkpoint after each real point so interrupted runs retain a tabular record.
            write_csvs(root, rows)
    return rows


def write_csvs(directory, rows):
    columns = list(dict.fromkeys(key for row in rows for key in row))
    for variable, filename in (("RD", "rd_sweep.csv"), ("VBIAS", "vbias_sweep.csv")):
        with (directory / filename).open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            writer.writerows(row for row in rows if row["sweep_variable"] == variable)


def compare_baseline(row, reference):
    checks = {"valid": row["status"] == "valid"}
    measurements = reference["dc"]["candidate"]["measurements"]
    checks.update({name: math.isclose(row[name], value, rel_tol=1e-7,
                                    abs_tol=1e-12 if name == "ID_A" else 1e-9)
                   if row.get(name) is not None else False for name, value in measurements.items()})
    comparisons = {"gain_real_V_per_V": reference["ac"]["samples"][0]["gain_real"],
                   "gain_dB": reference["ac"]["reference"]["magnitude_dB"],
                   "power_W": reference["dc"]["power"]["supply_power_delivered_W"],
                   "bandwidth_Hz": reference["ac"]["cutoff"]["upper_3dB_Hz"]}
    for name, expected in comparisons.items():
        actual = row.get(name)
        checks[name] = actual is None if expected is None else (
            actual is not None and math.isclose(actual, expected, rel_tol=1e-7, abs_tol=1e-12))
    checks["bandwidth_status"] = row["bandwidth_status"] == reference["ac"]["cutoff"]["status"]
    return {"checks": checks, "matches": all(checks.values())}


def run(args):
    if args.baseline_result is None:
        raise ValueError("Provide --baseline-result from a verified matching AC baseline")
    reference_path = Path(args.baseline_result).resolve()
    if not reference_path.is_relative_to(ROOT):
        raise ValueError("Baseline must be inside this workspace")
    source_path = ROOT / "circuits" / "common_source_op.cir"
    source = source_path.read_text(encoding="utf-8")
    parameters = circuit_parameters(source_path)
    caps = {name: getattr(args, name) for name in ("cgs", "cgd", "cdb")}
    sweep = (args.points_per_decade, args.f_start, args.f_stop)
    reference = json.loads(reference_path.read_text(encoding="utf-8"))
    config = reference["configuration"]
    expected_sweep = {"points_per_decade": args.points_per_decade, "start_Hz": args.f_start, "stop_Hz": args.f_stop}
    if (not reference.get("verified") or reference["model_parameters"] != parameters or
            config["capacitances_F"] != caps or config["sweep"] != expected_sweep):
        raise ValueError("Baseline JSON must be verified and match the exact circuit, capacitances and sweep")
    executable, original = find_ltspice(args.ltspice), startup_settings()
    output = ROOT / "outputs"
    output.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="phase2a_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_", dir=output))
    print("Sweep directory: " + str(root), flush=True)
    manifest = {"model_parameters": parameters, "capacitances_F": caps,
                "capacitance_note": args.capacitance_note or "Zero: no external capacitances",
                "sweep": expected_sweep, "rd_values_ohm": args.rd_values, "vbias_values_V": args.vbias_values,
                "baseline_reference": str(args.baseline_result),
                "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
                "range_note": "RD extends across the ~7.84 kohm saturation boundary at VBIAS=2 V; VBIAS includes cutoff and triode probes"}
    write_json(root / "manifest.json", manifest)
    evaluator = lambda directory, text, params: measure_point(directory, text, params, caps, sweep,
                                                             executable, original, args.timeout)
    # Stop before all sweeps if the baseline differs. Keep the discrepancy for review.
    baseline = evaluator(root / "baseline", source, parameters)
    comparison = compare_baseline(baseline, reference)
    write_json(root / "baseline_comparison.json", comparison)
    if not comparison["matches"]:
        raise RuntimeError("Baseline discrepancy; sweep stopped before proceeding: " + str(root))
    rows = execute_sweeps(source, parameters, args.rd_values, args.vbias_values, root, evaluator)
    plots = write_plots(root, rows, "Cgs/Cgd/Cdb [F]: {} | {}".format(list(caps.values()), manifest["capacitance_note"]))
    repeated = [compare_baseline(row, reference) for row in rows
                if row["RD_ohm"] == parameters["RD"] and row["VBIAS_V"] == parameters["VBIAS"]]
    counts = {status: sum(row["status"] == status for row in rows)
              for status in ("valid", "invalid_region", "simulation_failed", "measurement_failed")}
    success = not counts["simulation_failed"] and not counts["measurement_failed"] and all(c["matches"] for c in repeated)
    summary = {"completed": True, "execution_success": success, "baseline_comparison": comparison,
               "repeated_baseline_comparisons": repeated, "counts": counts, "rows": rows, "plots": plots,
               "note": "Invalid-region diagnostic values are retained, flagged and excluded from valid-design interpretation; no missing bandwidth is filled"}
    write_json(root / "summary.json", summary)
    print(json.dumps(counts, indent=2))
    print("Report: " + str(root / "plots.html"))
    if not success:
        raise RuntimeError("Sweep completed with failures or baseline mismatch; inspect " + str(root))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ltspice")
    parser.add_argument("--rd-values", nargs="+", type=float, default=DEFAULT_RD)
    parser.add_argument("--vbias-values", nargs="+", type=float, default=DEFAULT_VBIAS)
    for name in ("cgs", "cgd", "cdb"):
        parser.add_argument("--" + name, type=float, default=0)
    parser.add_argument("--capacitance-note")
    parser.add_argument("--baseline-result", type=Path, required=True,
                        help="Existing verified Phase 1B JSON matching capacitances and sweep")
    parser.add_argument("--f-start", type=float, default=1)
    parser.add_argument("--f-stop", type=float, default=1e10)
    parser.add_argument("--points-per-decade", type=int, default=80)
    parser.add_argument("--timeout", type=float, default=60)
    args = parser.parse_args()
    numbers = args.rd_values + args.vbias_values + [args.cgs, args.cgd, args.cdb, args.f_start, args.f_stop, args.timeout]
    if not all(math.isfinite(v) for v in numbers):
        parser.error("All numeric arguments must be finite")
    if (min(args.rd_values) <= 0 or min(args.vbias_values) < 0 or min(args.cgs, args.cgd, args.cdb) < 0 or
            args.f_start <= 0 or args.f_stop <= args.f_start or args.timeout <= 0 or args.points_per_decade < 2):
        parser.error("Invalid parameter range, capacitance, frequency, resolution or timeout")
    if any((args.cgs, args.cgd, args.cdb)) and not (args.capacitance_note or "").strip():
        parser.error("Nonzero capacitances require explicit --capacitance-note")
    args.baseline_result = args.baseline_result.resolve()
    if not args.baseline_result.is_relative_to(ROOT):
        parser.error("Baseline reference must be inside the AnalogOpt workspace")
    try:
        run(args)
    except (OSError, ValueError, KeyError, RuntimeError, OverflowError) as error:
        print("ERROR: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

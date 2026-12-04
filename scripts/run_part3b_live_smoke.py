"""Approved deterministic live smoke: four submissions, at most six launches, no retries."""

import argparse
import cmath
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import uuid

from ac_analysis import parse_ac_raw
from benchmark import Experiment, FAILURES, SpiceEvaluator, observation
from optimization import feasibility
from run_common_source import parse_op_raw
from run_common_source_ac import build_variant
from run_optimization import CAPS, SWEEP, write_json
from run_smoke import ROOT, read_log, startup_settings
from run_sweeps import parameterize


HISTORY = ROOT / "outputs/phase2b_20261016T192835Z_tggxe_t6"
CASES = (("candidate_020", 2000, 2.0, "saturation", True),
         ("candidate_016", 2000, 0.8, "cutoff", False),
         ("candidate_052", 8000, 2.0, "triode", False),
         ("candidate_002", 500, 1.2, "saturation", True))
FIELDS = ("VG_V", "VD_V", "VS_V", "VGS_V", "VDS_V", "VTO_V", "ID_A",
          "saturation_margin_V", "gain_real_V_per_V", "gain_imag_V_per_V",
          "gain_magnitude_V_per_V", "gain_dB", "bandwidth_Hz", "power_W")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(exclude=None):
    """Only existing project evidence/source/documentation, never private folders or .git."""
    paths = [p for p in ROOT.iterdir() if p.is_file()]
    for name in ("circuits", "scripts", "tests", "docs", "research_workspace", "ui", "demo", "outputs"):
        paths.extend(p for p in (ROOT / name).rglob("*") if p.is_file()
                     and (exclude is None or not p.is_relative_to(exclude)))
    return {p.relative_to(ROOT).as_posix(): digest(p) for p in sorted(paths)}


def compare(name, actual, expected):
    absolute = 1e-12 if name == "ID_A" else 1e-9 if name.endswith("_V") else 1e-12
    matches = actual is None if expected is None else (
        actual is not None and math.isclose(actual, expected, rel_tol=1e-7, abs_tol=absolute))
    return {"actual": actual, "historical": expected,
            "absolute_error": None if actual is None or expected is None else abs(actual - expected),
            "relative_tolerance": 1e-7, "absolute_tolerance": absolute, "matches": matches}


def raw_check(root, record, expect_region, expect_ac):
    """Read simulator files, then calculate formulas separately from evaluator result fields."""
    row = record["row"]
    folder = root / row["id"]
    values = parse_op_raw(folder / "op/circuit.raw")
    vg, vd, vs = (values[k] for k in ("v(g)", "v(d)", "v(s)"))
    vgs, vds = vg - vs, vd - vs
    vov = vgs - row["VTO_V"]
    region = ("unsupported_reverse_bias" if vds < 0 else "cutoff" if vov <= 0
              else "saturation" if vds >= vov else "triode")
    calculated = {"VG_V": vg, "VD_V": vd, "VS_V": vs, "VGS_V": vgs, "VDS_V": vds,
                  "ID_A": values["id(m1)"], "saturation_margin_V": vds - vov,
                  "power_W": -values["v(supply)"] * values["i(vdd)"]}
    checks = {name: compare(name, row[name], value)["matches"] for name, value in calculated.items()}
    checks.update(region=region == row["region"] == expect_region,
                  mask=record["observation"] == observation(row),
                  feasibility=all(row[k] == v for k, v in feasibility(row).items()))
    evidence = {"dc_raw_values": values, "derived": calculated, "VOV_V": vov,
                "calculated_region": region, "checks": checks}
    if expect_ac:
        points = parse_ac_raw(folder / "ac/circuit.raw")
        gains = [p["values"]["v(d)"] / p["values"]["v(g)"] for p in points]
        db = [20 * math.log10(abs(g)) for g in gains]
        target, cutoff, bracket = db[0] - 3.0, None, None
        for i in range(1, len(points)):
            if db[i - 1] > target >= db[i]:
                f0, f1 = points[i - 1]["frequency_Hz"], points[i]["frequency_Hz"]
                fraction = (target - db[i - 1]) / (db[i] - db[i - 1])
                cutoff = 10 ** (math.log10(f0) + fraction * (math.log10(f1) - math.log10(f0)))
                bracket = [f0, f1]
                break
        calculated_ac = {"gain_real_V_per_V": gains[0].real, "gain_imag_V_per_V": gains[0].imag,
                         "gain_magnitude_V_per_V": abs(gains[0]), "gain_dB": db[0], "bandwidth_Hz": cutoff}
        checks.update({name: compare(name, row[name], value)["matches"] for name, value in calculated_ac.items()})
        phase_error = abs((row["gain_phase_deg"] - math.degrees(cmath.phase(gains[0])) + 180) % 360 - 180)
        checks["phase"] = phase_error <= 1e-7
        evidence["ac"] = {"first_frequency_Hz": points[0]["frequency_Hz"],
                          "last_frequency_Hz": points[-1]["frequency_Hz"], "points": len(points),
                          "target_dB": target, "bracket_Hz": bracket,
                          "calculated": calculated_ac, "phase_error_deg": phase_error,
                          "minimum_dB": min(db), "last_dB": db[-1]}
    else:
        checks["ac_skipped"] = (not (folder / "ac").exists() and
                                row["analyses"]["ac"]["executed"] is False and
                                bool(row["analyses"]["ac"]["skip_reason"]))
    evidence["matches"] = all(checks.values())
    return evidence


def review_record(root, record, old, expect_region, expect_ac):
    """Keep simulator failures primary; absent measurements are never compared/read."""
    row = record["row"]
    item = {"id": row["id"], "historical_id": old["id"], "row": row,
            "observation": record["observation"], "comparisons": {}, "state_checks": {},
            "raw_verification": {"status": "unavailable", "matches": False},
            "simulation_failure": None, "verification_error": None, "matches": False}
    if row["status"] in FAILURES:
        key = "simulation_failure" if row["status"] == "simulation_failed" else "verification_error"
        item[key] = row.get("reason") or row["status"]
        item["comparison_status"] = "unavailable"
        return item
    try:
        item["comparisons"] = {name: compare(name, row.get(name), old.get(name)) for name in FIELDS}
        item["state_checks"] = {name: row.get(name) == old.get(name) for name in
                                ("status", "region", "bandwidth_status", "dc_validated", "ac_validated", "optimization_feasible")}
        actual_phase, old_phase = row.get("gain_phase_deg"), old.get("gain_phase_deg")
        if actual_phase is None or old_phase is None:
            item["phase_comparison_status"] = "unavailable"
            item["state_checks"]["phase"] = actual_phase is None and old_phase is None
        else:
            phase_error = abs((actual_phase - old_phase + 180) % 360 - 180)
            item["phase_comparison_status"] = "available"
            item["state_checks"]["phase"] = phase_error <= 1e-7
        required = [root / row["id"] / "op/circuit.raw"]
        if expect_ac:
            required.append(root / row["id"] / "ac/circuit.raw")
        if any(not p.is_file() for p in required):
            raise ValueError("Required successful-analysis RAW evidence unavailable")
        item["raw_verification"] = raw_check(root, record, expect_region, expect_ac)
        item["comparison_status"] = "available"
        item["matches"] = (item["raw_verification"]["matches"] and
                           all(c["matches"] for c in item["comparisons"].values()) and
                           all(item["state_checks"].values()))
        if not item["matches"]:
            item["verification_error"] = "Historical or raw-evidence comparison mismatch"
    except Exception as error:
        item["verification_error"] = type(error).__name__ + ": " + str(error)
    return item


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute-approved-smoke", action="store_true", required=True)
    parser.add_argument("--ltspice", type=Path, required=True)
    args = parser.parse_args()
    executable = args.ltspice.resolve()
    if not executable.is_file() or executable.name.lower() != "ltspice.exe":
        raise RuntimeError("Approved installed LTspice executable unavailable; no launches")
    if sys.version_info[:3] != (3, 14, 7) or sys.prefix == sys.base_prefix:
        raise RuntimeError("Expected isolated CPython 3.14.7; no launches")
    originals = startup_settings()  # Read relevant startup confirmation; never write global settings.
    settings_path = Path(os.environ["APPDATA"]) / "LTspice.ini"
    settings_before = digest(settings_path)
    evaluator = SpiceEvaluator(executable, originals)
    historical = []
    for old_id, rd, bias, region, ac in CASES:
        detail = json.loads((HISTORY / old_id / "result.json").read_text(encoding="utf-8"))
        row = detail["summary"]
        if (row["RD_ohm"], row["VBIAS_V"], row["region"]) != (rd, bias, region):
            raise RuntimeError("Historical candidate mismatch; no launches")
        if detail["capacitances_F"] != CAPS:
            raise RuntimeError("Capacitance assumptions changed; no launches")
        source = parameterize(evaluator.source, {"RD": rd, "VBIAS": bias})
        for stage, sweep in (("op", None), ("ac", SWEEP)) if ac else (("op", None),):
            folder = HISTORY / old_id / stage
            for name in ("circuit.raw", "circuit.log", "execution.json", "circuit.cir"):
                if not (folder / name).is_file():
                    raise RuntimeError("Missing historical evidence; no launches: " + str(folder / name))
            if (folder / "circuit.cir").read_text(encoding="utf-8") != build_variant(source, CAPS, sweep):
                raise RuntimeError("Historical/generated netlist differs; no launches")
        historical.append(row)
    before = snapshot()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    root = ROOT / "outputs" / ("part3b_live_smoke_" + stamp + "_" + uuid.uuid4().hex[:8])
    experiment = Experiment(root, evaluator, candidate_limit=4, launch_limit=6)
    write_json(root / "protected_before.json", before)
    write_json(root / "smoke_protocol.json", {"historical_root": str(HISTORY), "cases": CASES,
               "ltspice": str(executable), "maximum_candidates": 4, "maximum_launches": 6,
               "retry_policy": "none; stop on unexpected failure or validation discrepancy",
               "phase_tolerance_deg": 1e-7, "comparison_relative_tolerance": 1e-7,
               "global_settings_sha256_before": settings_before})
    print("OUTPUT=" + str(root), flush=True)
    comparisons, failure = [], None
    try:
        for (old_id, rd, bias, region, ac), old in zip(CASES, historical):
            record = experiment.submit({"RD_ohm": rd, "VBIAS_V": bias})
            row = record["row"]
            item = review_record(root, record, old, region, ac)
            comparisons.append(item)
            write_json(root / "smoke_comparisons.json", comparisons)
            print(json.dumps({"id": row["id"], "historical_id": old_id, "status": row["status"],
                              "region": row["region"], "budget": experiment.budget.totals()}, allow_nan=False), flush=True)
            if not item["matches"]:
                raise RuntimeError(item["simulation_failure"] or item["verification_error"] or "Verification unavailable")
    except Exception as error:
        failure = type(error).__name__ + ": " + str(error)
    finally:
        experiment.save()
        after = snapshot(exclude=root)
        changed = [p for p in before if before[p] != after.get(p)]
        added = [p for p in after if p not in before]
        settings_unchanged = settings_before == digest(settings_path)
        totals = experiment.budget.totals()
        budget_ok = (len(experiment.records) == 4 and totals["actual_spice_process_launches"] == 6
                     and totals["by_analysis_reserved"] == {"dc": 4, "ac": 2}
                     and totals["failed_attempts"] == 0 and totals["synthetic_executor_calls"] == 0)
        passed = not failure and len(comparisons) == 4 and not changed and not added and settings_unchanged and budget_ok
        validation = {"smoke_passed": passed, "failure": failure, "candidate_evaluations": len(experiment.records),
                      "simulation_failures": [i["simulation_failure"] for i in comparisons if i["simulation_failure"]],
                      "verification_errors": [i["verification_error"] for i in comparisons if i["verification_error"]],
                      "budget_within_limits": len(experiment.records) <= 4 and totals["reserved_attempts"] <= 6,
                      "budget": totals, "budget_matches_plan": budget_ok, "protected_files": len(before),
                      "changed_or_missing_protected_files": changed, "unexpected_added_files": added,
                      "global_settings_unchanged": settings_unchanged, "all_historical_comparisons_pass":
                      len(comparisons) == 4 and all(item["matches"] for item in comparisons),
                      "scope": "Live evaluator integration only; not Random Search research or human acceptance"}
        write_json(root / "protected_after.json", after)
        write_json(root / "smoke_validation.json", validation)
        print(json.dumps(validation, indent=2, allow_nan=False), flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

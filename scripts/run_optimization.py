"""Phase 2B: DC-first 64-point grid, bounded SPICE launches, and recorded-result Pareto replay."""

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import platform
import re
import sys
import tempfile
import time

from ac_analysis import extract_response, parse_ac_raw
from optimization import OBJECTIVES, feasibility, grid_candidates, pareto_front
from run_common_source import circuit_parameters, evaluate, parse_op_raw
from run_common_source_ac import analytical_check, build_variant, dc_comparison, launch, supply_power
from run_smoke import ROOT, find_ltspice, read_log, startup_settings
from run_sweeps import BASELINE_FILES, DEFAULT_RD, DEFAULT_VBIAS, compare_baseline, parameterize


CAPS = dict.fromkeys(("cgs", "cgd", "cdb"), 1e-12)
SWEEP = (80, 1, 1e10)
CAP_NOTE = "Hypothetical educational inputs: 1 pF per branch; no real-device or fabrication-process provenance"
FAILURES = {"simulation_failed", "measurement_failed", "budget_exhausted"}


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    # Windows scanners can briefly hold a destination against replacement. Only
    # retry this metadata rename; this never retries or launches a simulation.
    for attempt in range(5):
        try:
            temporary.replace(path)
            break
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(.02*(attempt+1))


class BudgetExceeded(RuntimeError):
    pass


class LaunchBudget:
    """Reserve and persist before each call; no retries, even after a failed start."""
    def __init__(self, directory, executor=launch):
        self.directory, self.executor, self.attempts = directory, executor, []

    def totals(self):
        confirmed = sum(attempt["process_started"] is True for attempt in self.attempts)
        unknown = sum(attempt["process_started"] is None for attempt in self.attempts)
        return {"planned_maximum_process_launches": 130, "reserved_attempts": len(self.attempts),
                "actual_process_launches": confirmed if not unknown else None,
                "confirmed_process_launches": confirmed, "unconfirmed_attempts": unknown,
                "unused_budget_slots": 130-len(self.attempts),
                "by_scope_and_analysis": dict(Counter(a["scope"] + ":" + a["analysis"] for a in self.attempts)),
                "failed_attempts": sum(a["state"] == "failed" for a in self.attempts)}

    def save(self):
        write_json(self.directory / "launch_ledger.json", {"totals": self.totals(), "attempts": self.attempts})

    def execute(self, scope, point_id, analysis, executable, directory, text, timeout, original):
        key = (scope, point_id, analysis)
        limit = 64 if scope == "candidate" else 1
        if scope not in ("candidate", "repeat") or analysis not in ("dc", "ac"):
            raise ValueError("Unknown budget category")
        if any((a["scope"], a["point_id"], a["analysis"]) == key for a in self.attempts):
            raise BudgetExceeded("Retries are disabled: " + str(key))
        if len(self.attempts) >= 130 or sum(a["scope"] == scope and a["analysis"] == analysis for a in self.attempts) >= limit:
            raise BudgetExceeded("Approved launch budget exhausted")
        attempt = {"attempt_id": len(self.attempts)+1, "scope": scope, "point_id": point_id, "analysis": analysis,
                   "state": "running", "process_started": None, "return_code": None, "failure": None,
                   "execution_path": (directory / "execution.json").relative_to(self.directory).as_posix()}
        self.attempts.append(attempt)
        self.save()
        try:
            raw = self.executor(executable, directory, text, timeout, original)
            attempt["state"] = "completed"
            return raw, attempt
        except BaseException as error:
            attempt.update(state="failed", failure=str(error))
            raise
        finally:
            execution = directory / "execution.json"
            try:
                metadata = json.loads(execution.read_text(encoding="utf-8"))
                if not isinstance(metadata, dict):
                    raise ValueError("Execution metadata must be an object")
                code = metadata.get("return_code")
                # G03 records start independently of exit; file existence is not a launch.
                if "process_started" in metadata:
                    launched = metadata["process_started"]
                    if launched is not None and type(launched) is not bool:
                        raise ValueError("Invalid process_started evidence")
                    if code is not None and (type(code) is not int or launched is not True):
                        raise ValueError("Inconsistent process/return-code evidence")
                else:
                    # Preserve compatibility with historical pre-G03 execution records.
                    if type(code) is not int:
                        raise ValueError("Execution record has no integer return code")
                    launched = True
                attempt.update(process_started=launched, return_code=code,
                               simulator_failure=metadata.get("failure"))
                if launched is not True or code != 0 or metadata.get("failure"):
                    attempt.update(state="failed", failure=attempt["failure"] or metadata.get("failure") or
                                   "Simulator execution did not complete successfully")
            except (OSError, ValueError, TypeError) as error:
                # Keep the charged reservation and unknown start; preserve the executor error.
                attempt.update(state="failed", failure=attempt["failure"] or
                               "Execution metadata unavailable: " + str(error))
            self.save()


def analysis_record():
    return {"attempted": False, "executed": False, "skip_reason": None, "return_code": None,
            "measurement_status": "not_run", "failure": None, "attempt_id": None, "files": {}}


def measure_design(root, candidate, source, parameters, budget, executable, original, timeout=60,
                   scope="candidate", diagnostic_ac=False, diagnostic_note=None):
    if diagnostic_ac and not (diagnostic_note or "").strip():
        raise ValueError("Diagnostic AC requires an explicit justification")
    directory = root / candidate["id"]
    directory.mkdir()
    row = {**candidate, "purpose": scope, "status": "pending", "reason": "", "region": None,
           "dc_validated": False, "ac_validated": False, "diagnostic_only": False,
           "result_directory": directory.relative_to(root).as_posix(),
           "bandwidth_status": "not_measured", "saturation_margin_V": None, "VTO_V": parameters["VTO"]}
    for name in ("VG_V", "VD_V", "VS_V", "VGS_V", "VDS_V", "ID_A", "power_W", "gain_real_V_per_V",
                 "gain_imag_V_per_V", "gain_magnitude_V_per_V", "gain_dB", "gain_phase_deg", "bandwidth_Hz", "reference_frequency_Hz"):
        row[name] = None
    stages = {"dc": analysis_record(), "ac": analysis_record()}
    detail = {"parameters": parameters, "capacitances_F": CAPS, "capacitance_note": CAP_NOTE, "analyses": stages}
    dc_reasons = []

    def simulate(kind):
        stage = stages[kind]
        folder = directory / ("op" if kind == "dc" else "ac")
        stage["attempted"] = True
        try:
            raw, attempt = budget.execute(scope, candidate["id"], kind, executable, folder,
                                          build_variant(source, CAPS, SWEEP if kind == "ac" else None), timeout, original)
            if attempt["state"] != "completed":
                raise RuntimeError(attempt.get("failure") or "Simulator did not complete successfully")
            stage["measurement_status"] = "pending"
            return raw
        finally:
            matching = [a for a in budget.attempts if a["scope"] == scope and a["point_id"] == candidate["id"] and a["analysis"] == kind]
            if matching:
                attempt = matching[-1]
                stage.update(executed=attempt["process_started"], attempt_id=attempt["attempt_id"],
                             return_code=attempt["return_code"], failure=attempt.get("failure") or attempt.get("simulator_failure"))
            for name in ("circuit.cir", "circuit.raw", "circuit.op.raw", "circuit.log", "execution.json", "stdout.txt", "stderr.txt"):
                if (folder / name).is_file():
                    stage["files"][name] = (folder / name).relative_to(root).as_posix()

    current, operation = "dc", "simulation"
    try:
        raw = simulate("dc")
        operation = "measurement"
        values = parse_op_raw(raw)
        dc = evaluate(values, parameters)
        detail["dc"] = dc
        row.update(dc["measurements"])
        row["region"] = dc["region"]["classification"]
        row["saturation_margin_V"] = dc["region"]["saturation_margin_V"]
        detail["power"] = supply_power(values)
        row["power_W"] = detail["power"]["supply_power_delivered_W"]
        dc_reasons = ["DC check failed: " + k for k, v in dc["checks"].items() if not v]
        if not math.isfinite(row["power_W"]) or row["power_W"] <= 0:
            dc_reasons.append("DC supply power must be finite and positive")
        row["dc_validated"] = dc["verified"] and not dc_reasons
        stages["dc"]["measurement_status"] = "valid" if row["dc_validated"] else "rejected"
        write_json(directory / "dc.json", {"dc": dc, "power": detail["power"], "rejection_reasons": dc_reasons})
        if not row["dc_validated"]:
            row.update(status="invalid_region" if row["region"] != "saturation" else "measurement_failed",
                       reason="; ".join(["DC rejected: " + row["region"]] + dc_reasons))
            if not diagnostic_ac:
                stages["ac"]["skip_reason"] = "DC-invalid; AC unnecessary for optimization scoring"
                row["bandwidth_status"] = "not_measured_dc_rejected"
                return row
            row["diagnostic_only"] = True
            detail["diagnostic_justification"] = diagnostic_note
        current, operation = "ac", "simulation"
        ac_raw = simulate("ac")
        operation = "measurement"
        response = extract_response(parse_ac_raw(ac_raw))
        detail["ac"] = response
        first = response["samples"][0]
        row.update(reference_frequency_Hz=first["frequency_Hz"], gain_real_V_per_V=first["gain_real"],
                   gain_imag_V_per_V=first["gain_imag"], gain_magnitude_V_per_V=first["magnitude_V_per_V"],
                   gain_dB=first["magnitude_dB"], gain_phase_deg=first["phase_deg"],
                   bandwidth_Hz=response["cutoff"]["upper_3dB_Hz"], bandwidth_status=response["cutoff"]["status"])
        ac_dc = evaluate(parse_op_raw(ac_raw.with_suffix(".op.raw")), parameters)
        detail["ac_bias_comparison"] = dc_comparison(dc["measurements"], ac_dc["measurements"])
        if not all(v["unchanged"] for v in detail["ac_bias_comparison"].values()):
            raise ValueError("AC solver bias differs from standalone .op")
        if row["diagnostic_only"]:
            stages["ac"]["measurement_status"] = "diagnostic_only"
        else:
            if not response["reference"]["valid"]:
                raise ValueError("Low-frequency gain reference unavailable")
            detail["analytical_cross_check"] = analytical_check(response, dc["measurements"], parameters, CAPS)
            if not detail["analytical_cross_check"]["agrees"]:
                raise ValueError("AC analytical cross-check failed")
            row.update(status="valid", ac_validated=True)
            stages["ac"]["measurement_status"] = "valid"
    except (OSError, ValueError, KeyError, RuntimeError, OverflowError) as error:
        row.update(status="budget_exhausted" if isinstance(error, BudgetExceeded) else
                   "simulation_failed" if operation == "simulation" else "measurement_failed",
                   reason="; ".join(dc_reasons + [str(error)]))
        stages[current]["failure"] = str(error)
        stages[current]["measurement_status"] = "not_run" if operation == "simulation" else "failed"
        if current == "dc":
            stages["ac"]["skip_reason"] = "DC execution or measurement failed"
    finally:
        row.update(feasibility(row))
        row["analyses"] = stages
        detail["summary"] = row
        write_json(directory / "result.json", detail)
    return row


def checkpoint(root, rows, repeat, budget, completed=False, failure=None, comparisons=None):
    front = pareto_front(rows)
    summary = {"completed": completed, "execution_success": completed and failure is None, "failure": failure,
               "counts": dict(Counter(row["status"] for row in rows)), "candidate_count": len(rows),
               "feasible_count": sum(feasibility(row)["optimization_feasible"] for row in rows),
               "pareto_ids": [r["id"] for r in front], "rows": rows, "baseline_repeat": repeat,
               "baseline_comparisons": comparisons or {}, "budget": budget.totals()}
    write_json(root / "summary.json", summary)
    write_json(root / "pareto.json", {"objectives": OBJECTIVES, "candidate_ids": summary["pareto_ids"], "points": front,
                                      "provisional": not summary["execution_success"]})
    columns = [k for k in rows[0] if k not in ("analyses", "objectives", "exclusion_reasons")] if rows else ["id"]
    with (root / "evaluations.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns + ["exclusion_reasons", "dc_executed", "ac_executed", "ac_skip_reason"])
        writer.writeheader()
        for row in rows:
            writer.writerow({**{k: row[k] for k in columns}, "exclusion_reasons": "; ".join(row["exclusion_reasons"]),
                             "dc_executed": row["analyses"]["dc"]["executed"], "ac_executed": row["analyses"]["ac"]["executed"],
                             "ac_skip_reason": row["analyses"]["ac"]["skip_reason"]})
    return summary


def execute_plan(root, candidates, evaluator, reference, budget):
    rows, repeat, failure, comparisons = [], None, None, {}
    checkpoint(root, rows, repeat, budget)
    try:
        for i, candidate in enumerate(candidates):
            row = evaluator(candidate, "candidate")
            rows.append(row)
            print("{} RD={} VBIAS={}: {} / {}".format(row["id"], row["RD_ohm"], row["VBIAS_V"], row["status"],
                                                       "feasible" if row["optimization_feasible"] else "excluded"), flush=True)
            checkpoint(root, rows, repeat, budget, comparisons=comparisons)
            if row["status"] in FAILURES:
                raise RuntimeError("Unexpected candidate failure: " + row["id"] + ": " + row["reason"])
            if i == 0:
                comparisons["initial"] = compare_baseline(row, reference)
                if not comparisons["initial"]["matches"]:
                    raise RuntimeError("Initial baseline differs from the accepted reference; grid stopped")
        repeat = evaluator({**candidates[0], "id": "baseline_repeat"}, "repeat")
        comparisons["final"] = compare_baseline(repeat, reference)
        if repeat["status"] in FAILURES or not comparisons["final"]["matches"]:
            raise RuntimeError("Final baseline repeat failed or differs from accepted reference")
        if not pareto_front(rows):
            failure = "No feasible candidates; empty Pareto set, no best design"
    except (OSError, ValueError, KeyError, RuntimeError, OverflowError) as error:
        failure = str(error)
    return checkpoint(root, rows, repeat, budget, completed=len(rows) == len(candidates) and repeat is not None,
                      failure=failure, comparisons=comparisons)


def replay(root):
    """Recompute eligibility and Pareto set from point JSON, without SPICE or trusting cached objectives."""
    root = Path(root).resolve()
    if not root.is_relative_to(ROOT):
        raise ValueError("Replay must stay in the workspace")
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    rows = []
    for candidate in manifest["candidates"]:
        if not re.fullmatch(r"candidate_\d{3}", candidate["id"]):
            raise ValueError("Invalid candidate ID in manifest")
        path = root / candidate["id"] / "result.json"
        if not path.is_file():
            continue
        detail = json.loads(path.read_text(encoding="utf-8"))
        row = detail["summary"]
        if any(row[key] != candidate[key] for key in ("id", "RD_ohm", "VBIAS_V")):
            raise ValueError("Candidate identity changed in recorded JSON")
        if feasibility(row) != {key: row[key] for key in ("optimization_feasible", "exclusion_reasons", "objectives")}:
            raise ValueError("Recorded feasibility disagrees with recomputation")
        rows.append(row)
    ids = [r["id"] for r in pareto_front(rows)]
    saved = json.loads((root / "pareto.json").read_text(encoding="utf-8"))
    summary = json.loads((root / "summary.json").read_text(encoding="utf-8"))
    return {"recorded_candidates": len(rows), "expected_candidates": len(manifest["candidates"]),
            "pareto_ids": ids, "matches_saved": ids == saved["candidate_ids"] == summary["pareto_ids"],
            "complete": summary["execution_success"] and len(rows) == len(manifest["candidates"])}


def run(args):
    if args.replay:
        result = replay(args.replay)
        print(json.dumps(result, indent=2))
        return 0 if result["matches_saved"] and result["complete"] else 1
    if args.diagnostic_ac and not (args.diagnostic_note or "").strip():
        raise ValueError("--diagnostic-ac requires --diagnostic-note")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise ValueError("Timeout must be finite and positive")
    source_path = ROOT / "circuits/common_source_op.cir"
    source, params = source_path.read_text(encoding="utf-8"), circuit_parameters(source_path)
    if args.baseline_result is None:
        raise ValueError("Live Grid requires an explicit --baseline-result; Replay does not")
    reference_path = Path(args.baseline_result).resolve()
    if not reference_path.is_relative_to(ROOT):
        raise ValueError("Baseline must be inside workspace")
    reference = json.loads(reference_path.read_text(encoding="utf-8"))
    if (not reference.get("verified") or reference["model_parameters"] != params or
            reference["configuration"]["capacitances_F"] != CAPS or
            reference["configuration"]["sweep"] != {"points_per_decade": 80, "start_Hz": 1, "stop_Hz": 1e10}):
        raise ValueError("Baseline configuration must match the approved model/capacitances/sweep")
    executable, original = find_ltspice(args.ltspice), startup_settings()
    candidates = grid_candidates(DEFAULT_RD, DEFAULT_VBIAS)
    output = ROOT / "outputs"
    output.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="phase2b_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_", dir=output))
    print("Phase 2B directory: " + str(root), flush=True)
    sources = [source_path, *[ROOT / "scripts" / name for name in ("optimization.py", "run_optimization.py", "run_sweeps.py",
               "run_common_source.py", "run_common_source_ac.py", "ac_analysis.py", "run_smoke.py")]]
    manifest = {"method": "deterministic full grid with exact Pareto dominance", "candidates": candidates,
                "model_parameters": params, "capacitances_F": CAPS, "capacitance_note": CAP_NOTE,
                "sweep": {"points_per_decade": 80, "start_Hz": 1, "stop_Hz": 1e10}, "objectives": OBJECTIVES,
                "budget_plan": {"candidate_dc": 64, "candidate_ac": 64, "final_baseline": 2, "total": 130},
                "retries": 0, "diagnostic_ac": args.diagnostic_ac, "diagnostic_note": args.diagnostic_note,
                "timeout_seconds": args.timeout, "baseline_reference": str(reference_path.relative_to(ROOT)),
                "baseline_sha256": hashlib.sha256(reference_path.read_bytes()).hexdigest(),
                "source_sha256": {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources},
                "python": sys.version, "python_executable": sys.executable, "platform": platform.platform(),
                "ltspice_executable": str(executable), "invocation": sys.argv, "random_seed": None,
                "seed_note": "No randomness", "created_UTC": datetime.now(timezone.utc).isoformat()}
    write_json(root / "manifest.json", manifest)
    budget = LaunchBudget(root)
    def evaluator(candidate, scope):
        overrides = {"RD": candidate["RD_ohm"], "VBIAS": candidate["VBIAS_V"]}
        return measure_design(root, candidate, parameterize(source, overrides), dict(params, **overrides), budget,
                              executable, original, args.timeout, scope, args.diagnostic_ac, args.diagnostic_note)
    summary = execute_plan(root, candidates, evaluator, reference, budget)
    first_log = root / candidates[0]["id"] / "op/circuit.log"
    manifest["ltspice_version_from_log"] = read_log(first_log).splitlines()[0] if first_log.is_file() else None
    write_json(root / "manifest.json", manifest)
    verification = replay(root)
    write_json(root / "reproducibility.json", verification)
    print(json.dumps({"output": str(root), "counts": summary["counts"], "feasible_count": summary["feasible_count"],
                      "pareto_ids": summary["pareto_ids"], "budget": summary["budget"], "failure": summary["failure"],
                      "reproducibility": verification}, indent=2), flush=True)
    return 0 if summary["execution_success"] and verification["matches_saved"] and verification["complete"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ltspice")
    parser.add_argument("--baseline-result", type=Path, help="Explicit verified matching baseline for live Grid only")
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--diagnostic-ac", action="store_true")
    parser.add_argument("--diagnostic-note")
    parser.add_argument("--replay", type=Path, help="Read-only recomputation from a recorded Phase 2B directory; no SPICE")
    args = parser.parse_args()
    try:
        return run(args)
    except (OSError, ValueError, KeyError, RuntimeError, OverflowError) as error:
        print("ERROR: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

"""One approved real DC launch only. No AC, search, retries or library installation."""

import argparse
from functools import partial
import json
import os
from pathlib import Path
import sys

from benchmark import LaunchLedger, missing_row, observation
from optimization import feasibility
from run_common_source import evaluate, parse_op_raw
from run_common_source_ac import build_variant, launch, supply_power
from run_optimization import CAPS, write_json
from run_part3b_live_smoke import HISTORY, compare, digest, snapshot
from run_smoke import ROOT, read_log, startup_settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute-approved-dc", action="store_true", required=True)
    parser.add_argument("--ltspice", type=Path, required=True)
    parser.add_argument("--local-appdata", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.output.resolve()
    if not root.is_relative_to(ROOT / "outputs") or not root.is_dir():
        raise ValueError("Use a prepared independent experiment directory inside outputs")
    if sys.version_info[:3] != (3, 14, 7) or sys.prefix == sys.base_prefix:
        raise ValueError("Preserve isolated CPython 3.14.7")
    executable = args.ltspice.resolve()
    if not executable.is_file():
        raise ValueError("Installed executable missing; no launch")
    original = startup_settings()
    settings_path = Path(os.environ["APPDATA"]) / "LTspice.ini"
    settings_hash = digest(settings_path)
    local = args.local_appdata.resolve()
    for relative in ("LTspice/lib/cmp/standard.mos", "LTspice/lib/sym/nmos.asy"):
        with (local / relative).open("rb") as handle:
            if not handle.read(1):
                raise ValueError("Existing library preflight failed; no launch")
    historical = json.loads((HISTORY / "candidate_020/result.json").read_text(encoding="utf-8"))
    from run_common_source import circuit_parameters
    source = (ROOT / "circuits/common_source_op.cir").read_text(encoding="utf-8")
    parameters = circuit_parameters(ROOT / "circuits/common_source_op.cir")
    text = build_variant(source, CAPS)
    if (parameters != historical["parameters"] or CAPS != historical["capacitances_F"] or
            text != (HISTORY / "candidate_020/op/circuit.cir").read_text(encoding="utf-8")):
        raise ValueError("Historical DC circuit mismatch; no launch")
    # This subdirectory is a one-use guard: a repeated command refuses before Popen.
    live = root / "live"
    live.mkdir()
    before = snapshot(exclude=root)
    write_json(root / "protected_before.json", before)
    environment = {"changed_key": "LOCALAPPDATA", "parent_before": os.environ.get("LOCALAPPDATA"),
                   "child_requested": str(local), "library_checks": "Existing standard.mos and nmos.asy readable",
                   "TEMP_TMP": "Per-run directory, unchanged launcher policy", "other_keys_modified": [],
                   "global_settings_sha256_before": settings_hash}
    write_json(root / "environment.json", environment)
    executor = partial(launch, local_appdata=local)
    budget = LaunchLedger(live, 1, 1, executor, "ltspice")
    candidate = {"id": "candidate_000", "RD_ohm": 2000, "VBIAS_V": 2.0}
    (live / candidate["id"]).mkdir()
    row = missing_row(candidate, "pending", "One DC-only candidate; AC not approved")
    row.update(gain_phase_deg=None, gain_real_V_per_V=None, gain_imag_V_per_V=None,
               gain_dB=None, analyses={"dc": {"executed": False},
                                      "ac": {"executed": False, "skip_reason": "Not approved: DC-only verification"}})
    record = {"candidate_evaluations": 1, "row": row, "observation": observation(row)}
    write_json(live / "evaluations.json", record)
    dc, comparisons, simulation_failure, verification_error = None, {}, None, None
    operation = "simulation"
    try:
        raw, attempt = budget.execute("candidate", candidate["id"], "dc", executable,
                                      live / candidate["id"] / "op", text, 60, original)
        if attempt["state"] != "completed":
            raise RuntimeError(attempt.get("failure") or "Incomplete executor evidence")
        operation = "verification"
        values = parse_op_raw(raw)
        dc = evaluate(values, parameters)
        row.update(dc["measurements"], region=dc["region"]["classification"],
                   VTO_V=parameters["VTO"], VOV_V=dc["region"]["overdrive_V"],
                   saturation_margin_V=dc["region"]["saturation_margin_V"],
                   power_W=supply_power(values)["supply_power_delivered_W"],
                   dc_validated=dc["verified"], status="dc_only_validated", reason="AC not approved")
        comparisons = {name: compare(name, row[name], historical["summary"][name])
                       for name in (*dc["measurements"], "power_W", "saturation_margin_V")}
        write_json(live / "raw_dc_values.json", values)
        if not dc["verified"] or not all(c["matches"] for c in comparisons.values()):
            raise ValueError("DC checks or historical comparison failed")
    except Exception as error:
        if operation == "simulation":
            simulation_failure = type(error).__name__ + ": " + str(error)
            row.update(status="simulation_failed", reason=simulation_failure)
        else:
            verification_error = type(error).__name__ + ": " + str(error)
            row.update(status="verification_error", reason=verification_error)
    finally:
        attempts = budget.attempts
        row["analyses"]["dc"] = {"executed": attempts[0]["process_started"] if attempts else False,
                                  "return_code": attempts[0]["return_code"] if attempts else None}
        row.update(feasibility(row))  # DC-only evidence is never a three-objective candidate.
        record.update(observation=observation(row))
        write_json(live / "evaluations.json", record)
        after = snapshot(exclude=root)
        changed = [p for p in before if before[p] != after.get(p)]
        added = [p for p in after if p not in before]
        preserved = not changed and not added and digest(settings_path) == settings_hash
        totals = budget.totals()
        budget_ok = (totals["actual_spice_process_launches"] == 1 and totals["reserved_attempts"] == 1
                     and totals["confirmed_spice_by_analysis"] == {"dc": 1, "ac": 0})
        environment["parent_after"] = os.environ.get("LOCALAPPDATA")
        environment["parent_unchanged"] = environment["parent_before"] == environment["parent_after"]
        write_json(root / "environment.json", environment)
        result = {"dc_probe_passed": not simulation_failure and not verification_error and preserved and budget_ok,
                  "simulation_failed": simulation_failure, "verification_error": verification_error,
                  "candidate_evaluations": 1, "budget": totals, "dc": dc, "historical_comparisons": comparisons,
                  "protected_file_count": len(before), "changed_or_missing": changed, "unexpected_added": added,
                  "protected_files_and_global_settings_unchanged": preserved,
                  "scope": "Single DC-only environment verification; no AC or full smoke acceptance"}
        write_json(root / "protected_after.json", after)
        write_json(root / "dc_probe_result.json", result)
        print(json.dumps(result, indent=2, allow_nan=False), flush=True)
    return 0 if result["dc_probe_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

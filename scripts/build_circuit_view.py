"""Export one offline circuit: default design inputs or one saved Random candidate. No SPICE."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
from urllib.parse import quote
import os
import uuid

from engineering_trace import close, parse_circuit
from optimization import OBJECTIVES as OPTIMIZATION_OBJECTIVES, feasibility
from run_common_source_ac import build_variant
from run_sweeps import parameterize


ROOT = Path(__file__).resolve().parents[1]
OBJECTIVES = tuple(OPTIMIZATION_OBJECTIVES)
MEASUREMENTS = ("VG_V", "VD_V", "VS_V", "ID_A", "VGS_V", "VDS_V",
                "saturation_margin_V", "gain_real_V_per_V", "gain_imag_V_per_V",
                "gain_magnitude_V_per_V", "gain_dB", "gain_phase_deg",
                "reference_frequency_Hz", "bandwidth_Hz", "power_W")


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def inside(path, boundary=None):
    path, boundary = Path(path).resolve(), Path(boundary or ROOT).resolve()
    if not path.is_relative_to(boundary):
        raise ValueError("Path is outside the authorised input/output boundary")
    return path


def read_object(path):
    def invalid_constant(_):
        raise ValueError("Non-finite JSON number")
    value = json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=invalid_constant)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    def check(item):
        if isinstance(item, float) and not math.isfinite(item):
            raise ValueError("Non-finite JSON number")
        if isinstance(item, dict):
            for child in item.values():
                check(child)
        elif isinstance(item, list):
            for child in item:
                check(child)
    check(value)
    return value


def gate_ac_voltage(text):
    # parse_circuit has already verified that any supported AC amplitude equals 1.
    for line in text.splitlines()[1:]:
        tokens = line.split(";", 1)[0].split()
        if tokens and tokens[0].upper() == "VGATE":
            return 1.0 if len(tokens) == 7 else None
    raise ValueError("Missing supported gate source")


def default_data():
    source = (ROOT / "circuits/common_source_op.cir").read_text(encoding="utf-8")
    circuit = parse_circuit(source)
    if any(circuit["capacitances_F"].values()):
        raise ValueError("The default source must have zero external capacitance")
    return {"view_kind": "single_circuit", "mode": "default", "id": None, "seed": None,
            "source": "circuits/common_source_op.cir", "evidence_kind": "design_inputs",
            "source_status": "Source netlist checked; design inputs only, not simulated.",
            "point": {"circuit": circuit, "gate_ac_V": gate_ac_voltage(source), **dict.fromkeys(MEASUREMENTS)},
            "status": "not_simulated", "region": None, "bandwidth_status": "not_measured",
            "reason": "No simulation was requested. No operating point or performance is measured.",
            "VT_V": None, "VOV_V": None, "optimization_feasible": None, "pareto_member": None,
            "diagnostic_only": False, "observation": {"mask": dict.fromkeys(OBJECTIVES, False)},
            "analyses": {}, "evidence": [], "missing_evidence": [],
            "capacitance_note": "No external capacitors; no real-device parasitic extraction.",
            "measurement_note": "Not measured. VTO is a model input, not a measured threshold."}


def recorded_reason(row):
    """Only recognised engineering reasons are exported; never echo arbitrary exceptions."""
    value = row.get("reason", "")
    if isinstance(value, str) and re.fullmatch(
            r"DC rejected: (?:triode|cutoff|unsupported_reverse_bias)(?:; DC check failed: [a-z0-9_]+)*", value):
        return value
    if value == "Part 3B launch budget exhausted":
        return value
    if not value:
        return "No rejection reason recorded."
    return "Recorded failure/rejection; free-form details withheld. Inspect the local result JSON."


def candidate_data(experiment, candidate, output):
    experiment = inside(experiment)
    if not isinstance(candidate, str) or not re.fullmatch(r"candidate_\d{3}", candidate):
        raise ValueError("Use one exact candidate_NNN identifier")
    if inside(output).is_relative_to(experiment):
        raise ValueError("Output must not be inside the input experiment")
    point = inside(experiment / candidate, experiment)
    manifest = read_object(inside(experiment / "manifest.json", experiment))
    evaluations = read_object(inside(experiment / "evaluations.json", experiment))
    if (manifest.get("schema") != "analogopt.part3b.v1" or evaluations.get("schema") != manifest["schema"]
            or manifest.get("method") != "uniform_random_continuous"
            or manifest.get("evidence_kind") not in ("ltspice", "synthetic_fixture")):
        raise ValueError("Expected saved Part 3B Random evaluations, not a Plan or another method")
    if type(manifest.get("seed")) is not int or manifest["seed"] < 0:
        raise ValueError("Missing or invalid Random seed")
    records = evaluations.get("records")
    if not isinstance(records, list) or not all(isinstance(r, dict) and isinstance(r.get("candidate"), dict) for r in records):
        raise ValueError("Malformed candidate records")
    matches = [r for r in records if r["candidate"].get("id") == candidate]
    if len(matches) != 1:
        raise ValueError("Selected candidate must occur exactly once")
    record = matches[0]
    row = record["row"]
    detail = read_object(inside(point / "result.json", point))
    if not isinstance(row, dict) or detail.get("summary") != row or row.get("id") != candidate:
        raise ValueError("Candidate result and evaluation summary disagree")
    if row.get("result_directory") != candidate:
        raise ValueError("Unexpected candidate result directory")
    parameters, caps = detail["parameters"], detail["capacitances_F"]
    if (not isinstance(parameters, dict) or set(parameters) != {"VDD", "RD", "VBIAS", "VTO", "KP", "LAMBDA", "W", "L"}
            or not all(finite(v) for v in parameters.values())):
        raise ValueError("Missing or invalid saved circuit parameters")
    if (not isinstance(caps, dict) or set(caps) != {"cgs", "cgd", "cdb"}
            or not all(finite(v) and v >= 0 for v in caps.values()) or caps != manifest.get("capacitances_F")):
        raise ValueError("Missing or contradictory saved capacitances")
    for key, parameter in (("RD_ohm", "RD"), ("VBIAS_V", "VBIAS")):
        value = record["candidate"].get(key)
        if not finite(value) or row.get(key) != value or parameters[parameter] != value:
            raise ValueError("Candidate identity or parameter disagreement")
    allowed_statuses = {"pending", "valid", "invalid_region", "simulation_failed", "measurement_failed",
                        "budget_exhausted", "interface_failed", "invalid_candidate", "retry_blocked", "interrupted", "duplicate"}
    if row.get("status") not in allowed_statuses or row.get("region") not in (None, "saturation", "triode", "cutoff", "unsupported_reverse_bias"):
        raise ValueError("Unsupported recorded status/region")
    if any(type(row.get(k)) is not bool for k in ("optimization_feasible", "diagnostic_only", "dc_validated", "ac_validated")):
        raise ValueError("Missing recorded feasibility/validation flags")
    observation = record["observation"]
    if (not isinstance(observation, dict) or not isinstance(observation.get("values"), dict)
            or not isinstance(observation.get("mask"), dict) or set(observation["mask"]) != set(OBJECTIVES)):
        raise ValueError("Missing objective masks")
    if row.get("bandwidth_status") not in ("not_measured", "not_measured_dc_rejected", "found", "not_found_within_sweep", "reference_unavailable"):
        raise ValueError("Unsupported recorded bandwidth status")
    for key in MEASUREMENTS:
        if row.get(key) is not None and not finite(row[key]):
            raise ValueError("Invalid recorded measurement")
    for key in OBJECTIVES:
        mask = observation["mask"][key]
        if type(mask) is not bool or mask != finite(row.get(key)) or observation["values"].get(key) != row.get(key):
            raise ValueError("CV-01 feasibility inconsistency: objective value/mask disagreement: " + key)
    # Validate against the existing policy; never rewrite recorded decisions or rank candidates.
    assessed = feasibility(row)
    if row["optimization_feasible"] != assessed["optimization_feasible"]:
        raise ValueError("CV-01 feasibility inconsistency: recorded optimization_feasible={} but "
                         "optimization.feasibility={}. {}".format(
                             row["optimization_feasible"], assessed["optimization_feasible"],
                             "; ".join(assessed["exclusion_reasons"])))
    if "objectives" in row:
        recorded = row["objectives"]
        expected = assessed["objectives"]
        matches = recorded is None if expected is None else (
            isinstance(recorded, dict) and set(recorded) == set(OBJECTIVES)
            and all(finite(recorded[k]) and recorded[k] == expected[k] for k in OBJECTIVES))
        if not matches:
            raise ValueError("CV-01 feasibility inconsistency: recorded objectives disagree with existing policy")
    # Validate actual netlists without importing current defaults into historical results.
    netlists = []
    represented_text = None
    for stage in ("op", "ac"):
        path = inside(point / stage / "circuit.cir", point)
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            circuit = parse_circuit(text)
            if not re.search(r"^\.op\s*$" if stage == "op" else r"^\.ac\s+", text, re.M):
                raise ValueError("Netlist analysis does not match its evidence stage")
            if circuit["parameters"] != parameters or circuit["capacitances_F"] != caps:
                raise ValueError("Recorded netlist disagrees with saved inputs")
            if netlists and circuit != netlists[0]:
                raise ValueError("DC/AC circuit mismatch")
            netlists.append(circuit)
            represented_text = text
    reconstructed = not netlists
    if reconstructed:
        source_path = ROOT / "circuits/common_source_op.cir"
        source = source_path.read_text(encoding="utf-8")
        hashes = manifest.get("source_sha256")
        if not isinstance(hashes, dict) or hashes.get("circuits/common_source_op.cir") != hashlib.sha256(source_path.read_bytes()).hexdigest():
            raise ValueError("Cannot verify source provenance for an unexecuted design")
        baseline = parse_circuit(source)
        if any(parameters[k] != baseline["parameters"][k] for k in parameters if k not in ("RD", "VBIAS")):
            raise ValueError("Historical fixed parameters cannot be reconstructed from this source")
        circuit = parse_circuit(build_variant(parameterize(source, {"RD": parameters["RD"], "VBIAS": parameters["VBIAS"]}), caps))
    else:
        circuit = netlists[0]
    ledger_path = inside(experiment / "launch_ledger.json", experiment)
    ledger = read_object(ledger_path) if ledger_path.is_file() else None
    if ledger is not None and (not isinstance(ledger.get("attempts"), list) or not all(isinstance(a, dict) for a in ledger["attempts"])):
        raise ValueError("Malformed launch ledger")
    analyses = row.get("analyses", {})
    if detail.get("analyses") != analyses or not isinstance(analyses, dict) or set(analyses) != {"dc", "ac"}:
        raise ValueError("Missing or inconsistent analysis records")
    stages, evidence, missing = {}, [], []

    def evidence_file(path, label, boundary=point):
        path = inside(path, boundary)
        if path.is_file():
            evidence.append({"label": label, "href": quote(os.path.relpath(path, output).replace(os.sep, "/"), safe="/.")})
        else:
            missing.append(label)

    evidence_file(experiment / "manifest.json", "manifest.json", experiment)
    evidence_file(experiment / "evaluations.json", "evaluations.json", experiment)
    for name in ("launch_ledger.json", "metrics_input.json"):
        evidence_file(experiment / name, name, experiment)
    evidence_file(point / "result.json", "result.json")
    for kind, folder in (("dc", "op"), ("ac", "ac")):
        stage = analyses[kind]
        if not isinstance(stage, dict) or any(stage.get(k) is not None and type(stage[k]) is not bool for k in ("attempted", "executed")):
            raise ValueError("Invalid analysis execution flags")
        code = stage.get("return_code")
        if code is not None and type(code) is not int:
            raise ValueError("Invalid return code")
        attempts = [a for a in ledger["attempts"] if a.get("point_id") == candidate and a.get("analysis") == kind] if ledger else []
        if len(attempts) > 1:
            raise ValueError("Repeated analysis attempts are unsupported")
        if attempts:
            attempt = attempts[0]
            if (attempt.get("process_started") is not None and type(attempt["process_started"]) is not bool
                    or attempt.get("return_code") is not None and type(attempt["return_code"]) is not int):
                raise ValueError("Invalid ledger execution metadata types")
            if stage.get("executed") != attempt.get("process_started") or code != attempt.get("return_code"):
                raise ValueError("Analysis/ledger disagreement")
        elif ledger and stage.get("executed") is True:
            raise ValueError("Recorded execution is absent from the ledger")
        status = stage.get("measurement_status")
        if status not in ("not_run", "pending", "valid", "rejected", "failed", "diagnostic_only"):
            raise ValueError("Unsupported measurement status")
        stages[kind] = {"attempted": stage.get("attempted"), "executed": stage.get("executed"),
                        "return_code": code, "measurement_status": status,
                        "ledger_status": "available" if ledger else "unavailable"}
        files = stage.get("files", {})
        if not isinstance(files, dict):
            raise ValueError("Invalid evidence file map")
        for name in ("circuit.cir", "circuit.raw", "circuit.op.raw", "circuit.log", "execution.json"):
            path = inside(point / folder / name, point)
            if name in files and (not isinstance(files[name], str) or inside(experiment / files[name], point) != path):
                raise ValueError("Evidence path traversal or unexpected file")
            evidence_file(path, folder + "/" + name)
    dc_available = bool(detail.get("dc")) and stages["dc"]["measurement_status"] in ("valid", "rejected")
    ac_available = bool(detail.get("ac")) and stages["ac"]["measurement_status"] in ("valid", "diagnostic_only")
    if row["dc_validated"] and not dc_available or row["ac_validated"] and not ac_available:
        raise ValueError("Validation flags lack corresponding saved measurements")
    if reconstructed and (dc_available or ac_available or any(finite(row.get(k)) for k in MEASUREMENTS) or row["region"] is not None):
        raise ValueError("An unexecuted reconstructed design cannot contain measurements or a region")
    values = {k: row.get(k) for k in MEASUREMENTS}
    if dc_available:
        dc = detail["dc"]
        if not isinstance(dc, dict) or not isinstance(dc.get("measurements"), dict) or not isinstance(dc.get("region"), dict):
            raise ValueError("Malformed saved DC result")
        if any(dc["measurements"].get(k) != row.get(k) for k in ("VG_V", "VD_V", "VS_V", "ID_A", "VGS_V", "VDS_V")):
            raise ValueError("Saved DC measurement disagreement")
        if dc["region"].get("classification") != row["region"]:
            raise ValueError("Saved region disagreement")
        threshold, overdrive = dc["region"].get("threshold_V"), dc["region"].get("overdrive_V")
        if not finite(threshold) or not finite(overdrive) or not close(threshold, parameters["VTO"]):
            raise ValueError("Saved threshold/overdrive is invalid")
        if not finite(row.get("VGS_V")) or not close(overdrive, row["VGS_V"] - threshold):
            raise ValueError("Saved overdrive disagreement")
        if not isinstance(detail.get("power"), dict) or detail["power"].get("supply_power_delivered_W") != row.get("power_W"):
            raise ValueError("Saved power disagreement")
    else:
        for k in ("VG_V", "VD_V", "VS_V", "ID_A", "VGS_V", "VDS_V", "saturation_margin_V", "power_W"):
            values[k] = None
    if ac_available:
        ac = detail["ac"]
        if not isinstance(ac, dict) or not isinstance(ac.get("cutoff"), dict) or not isinstance(ac.get("reference"), dict):
            raise ValueError("Malformed saved AC result")
        if type(ac["reference"].get("valid")) is not bool:
            raise ValueError("Invalid AC reference validation flag")
        if ac["cutoff"].get("upper_3dB_Hz") != row.get("bandwidth_Hz") or ac["cutoff"].get("status") != row.get("bandwidth_status"):
            raise ValueError("Saved bandwidth disagreement")
        if not ac["reference"].get("valid"):
            if row["optimization_feasible"]:
                raise ValueError("CV-01 feasibility inconsistency: feasible candidate has an invalid saved AC reference")
            ac_available = False
        else:
            reference = ac["reference"]
            for key, ref_key in (("gain_magnitude_V_per_V", "magnitude_V_per_V"), ("gain_dB", "magnitude_dB"),
                                 ("gain_phase_deg", "phase_deg"), ("reference_frequency_Hz", "frequency_Hz")):
                if reference.get(ref_key) != row.get(key):
                    raise ValueError("Saved AC reference disagreement")
            samples = ac.get("samples")
            if not isinstance(samples, list) or not samples or not isinstance(samples[0], dict):
                raise ValueError("Missing recorded AC samples")
            if samples[0].get("gain_real") != row.get("gain_real_V_per_V") or samples[0].get("gain_imag") != row.get("gain_imag_V_per_V"):
                raise ValueError("Saved complex gain disagreement")
    if not ac_available:
        for k in MEASUREMENTS:
            if k.startswith("gain_") or k in ("reference_frequency_Hz", "bandwidth_Hz"):
                values[k] = None
    metrics_path = inside(experiment / "metrics_input.json", experiment)
    pareto = None
    if metrics_path.is_file():
        metrics = read_object(metrics_path)
        if not isinstance(metrics.get("pareto_ids"), list) or not all(isinstance(x, str) for x in metrics["pareto_ids"]):
            raise ValueError("Malformed recorded Pareto membership")
        pareto = candidate in metrics["pareto_ids"]
        if pareto and (not row["optimization_feasible"] or row["diagnostic_only"]):
            raise ValueError("Pareto membership contradicts recorded feasibility")
    gate_ac = gate_ac_voltage(represented_text) if represented_text else None
    data = {"view_kind": "single_circuit", "mode": "random", "id": candidate, "seed": manifest["seed"],
            "source": experiment.relative_to(ROOT).as_posix(), "evidence_kind": manifest["evidence_kind"],
            "source_status": "Reconstructed design schematic — NOT an executed or measured circuit. Source hash checked."
                             if reconstructed else "Recorded netlist checked against saved inputs. Saved results; RAW not freshly revalidated.",
            "point": {"circuit": circuit, "gate_ac_V": gate_ac, **values},
            "status": row["status"], "region": row["region"] if dc_available else None,
            "bandwidth_status": row.get("bandwidth_status", "unavailable"), "reason": recorded_reason(row),
            "VT_V": detail["dc"]["region"].get("threshold_V") if dc_available else None,
            "VOV_V": detail["dc"]["region"].get("overdrive_V") if dc_available else None,
            "optimization_feasible": row["optimization_feasible"], "pareto_member": pareto,
            "diagnostic_only": row["diagnostic_only"], "observation": {"mask": {k: observation["mask"][k] for k in OBJECTIVES}},
            "analyses": stages, "evidence": evidence, "missing_evidence": missing,
            "capacitance_note": "Recorded fixed capacitance inputs: " + ", ".join(f"{k}={v} F" for k, v in caps.items()) + ". No real-device parasitic validation claimed.",
            "measurement_note": "Saved processed results; this view does not reparse RAW. Re{Av} is not signed |Av|. Masks describe recorded availability, not feasibility."}
    if manifest["evidence_kind"] == "synthetic_fixture":
        data["source_status"] = "SYNTHETIC FIXTURE — NOT LTspice measurements. " + data["source_status"]
    return data


def build(output=None, experiment=None, candidate=None):
    if (experiment is None) != (candidate is None):
        raise ValueError("Experiment and candidate must be supplied together")
    destination = inside(output or ROOT / "outputs" / ("circuit_view_" + uuid.uuid4().hex), ROOT / "outputs")
    if destination == (ROOT / "outputs").resolve() or destination.exists():
        raise ValueError("Output must be a new directory below outputs; overwriting is forbidden")
    data = default_data() if experiment is None else candidate_data(experiment, candidate, destination)
    template = (ROOT / "ui/circuit_view.template.html").read_text(encoding="utf-8")
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")
    # One pass: untrusted data cannot introduce another template placeholder.
    replacements = {"__DATA__": encoded,
                    "__STYLES__": (ROOT / "ui/styles.css").read_text(encoding="utf-8"),
                    "__APP__": (ROOT / "ui/app.js").read_text(encoding="utf-8")}
    html = re.sub(r"__DATA__|__STYLES__|__APP__", lambda m: replacements[m[0]], template)
    destination.mkdir(parents=True, exist_ok=False)
    target = destination / "index.html"
    with target.open("x", encoding="utf-8") as handle:
        handle.write(html)
    return target, data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", type=Path, help="Existing Random experiment inside this project")
    parser.add_argument("--candidate", help="One exact candidate_NNN identifier; requires --experiment")
    parser.add_argument("--output", type=Path, help="New directory below outputs; never overwrites")
    args = parser.parse_args(argv)
    if (args.experiment is None) != (args.candidate is None):
        parser.error("--experiment and --candidate must be supplied together")
    try:
        target, _ = build(args.output, args.experiment, args.candidate)
        print("Circuit view: " + target.relative_to(ROOT).as_posix())
        print("Open index.html in Edge or Chrome. No simulation was performed.")
        return 0
    except (OSError, ValueError, KeyError, TypeError) as error:
        # Only these controlled, field-level diagnostics are safe to show verbatim.
        message = str(error) if isinstance(error, ValueError) and str(error).startswith("CV-01 feasibility inconsistency:") else type(error).__name__
        print("Circuit view not generated: " + message)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

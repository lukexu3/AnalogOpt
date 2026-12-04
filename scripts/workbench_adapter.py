"""Read saved Phase 2A/Grid/Random records into WP1 dictionaries, without writing.

API: load_experiment(path, workspace=ROOT), load_dataset(paths, workspace=ROOT).
No CLI, default experiment discovery, RAW parsing, candidate evaluation or ranking.
Unsupported/inconsistent necessary sources raise ContractError; optional raw evidence
can be missing without deleting measurements already present in result.json.
"""

from collections import Counter
import copy
import hashlib
import json
from pathlib import Path
import re

from engineering_trace import parse_circuit
from optimization import OBJECTIVES, feasibility
from workbench_schema import (SCHEMA, MEASUREMENT_UNITS, ContractError, close, finite,
                              quantity, reference, require, validate_ac, validate_dataset)


ROOT = Path(__file__).resolve().parents[1]
PRODUCERS = {
    "grid": ("scripts/run_optimization.py", "checkpoint",
             "d0e22d995e4a7cc22299e231668589691933421c45c69095b71834ee5df2db0e"),
    "random": ("scripts/benchmark.py", "Experiment.save/metric_input",
               "cc9fddc37b7d08e835c27c6408f06695a74c0246d480809f6cbd2d65e5de0af7"),
}
PARAM_UNITS = {"VDD": "V", "VBIAS": "V", "RD": "ohm", "VTO": "V", "KP": "A/V^2",
               "LAMBDA": "1/V", "W": "m", "L": "m"}
REGIONS = {None, "saturation", "triode", "cutoff", "unsupported_reverse_bias"}
STATUSES = {"pending", "valid", "invalid_region", "simulation_failed", "measurement_failed",
            "budget_exhausted", "interface_failed", "invalid_candidate", "retry_blocked", "interrupted", "duplicate"}


class _Source:
    """All paths, including missing optional files and symlinks, stay in this experiment."""

    def __init__(self, directory, workspace):
        self.root = Path(directory).resolve()
        require(self.root.is_relative_to(Path(workspace).resolve()) and self.root.is_dir(),
                "Experiment must be a directory inside the authorised workspace")
        self.id = self.root.name
        require(bool(re.fullmatch(r"[A-Za-z0-9_.-]+", self.id)), "Unsupported experiment identity")
        self.artifacts = {}

    def path(self, name):
        p = (self.root / name).resolve()
        require(p.is_relative_to(self.root), "Evidence path escapes its experiment")
        return p

    def artifact(self, name):
        p = self.path(name)
        key = p.relative_to(self.root).as_posix()
        if key not in self.artifacts:
            self.artifacts[key] = {"artifact_id": key, "original_experiment_id": self.id,
                                   "original_relative_path": key,
                                   "access_status": "available" if p.is_file() else "missing",
                                   "public_copy_ref": None, "transformation_status": "not_created",
                                   "content_sha256": None, "content_status": "existence_only" if p.is_file() else "missing"}
        return self.artifacts[key]

    def content(self, name):
        a = self.artifact(name)
        require(a["access_status"] == "available", "Required source missing: " + a["artifact_id"])
        b = self.path(name).read_bytes()
        a.update(content_sha256=hashlib.sha256(b).hexdigest(), content_status="read")
        return b.decode("utf-8-sig")

    def object(self, name, optional=False):
        a = self.artifact(name)
        if optional and a["access_status"] == "missing":
            return None

        def pairs(items):
            d = {}
            for k, v in items:
                require(k not in d, "Duplicate JSON key in " + a["artifact_id"])
                d[k] = v
            return d

        def invalid(_):
            raise ContractError("Nonfinite JSON constant in " + a["artifact_id"])

        try:
            value = json.loads(self.content(name), object_pairs_hook=pairs, parse_constant=invalid)
        except (UnicodeError, json.JSONDecodeError) as error:
            raise ContractError("Unreadable JSON source: " + a["artifact_id"]) from error
        require(isinstance(value, dict), "Expected a JSON object: " + a["artifact_id"])

        def numbers(x):
            if isinstance(x, float):
                require(finite(x), "Nonfinite JSON number in " + a["artifact_id"])
            elif isinstance(x, dict):
                for v in x.values():
                    numbers(v)
            elif isinstance(x, list):
                for v in x:
                    numbers(v)
        numbers(value)
        return value


def _format(manifest):
    if manifest.get("schema") == "analogopt.part3b.v1":
        require(manifest.get("method") == "uniform_random_continuous", "Unsupported Random method")
        require(manifest.get("evidence_kind") in {"ltspice", "synthetic_fixture"}, "Unknown evidence kind")
        require(type(manifest.get("seed")) is int and manifest["seed"] >= 0, "Invalid Random seed")
        return "random"
    if manifest.get("method") == "deterministic full grid with exact Pareto dominance":
        return "grid"
    require(all(k in manifest for k in ("rd_values_ohm", "vbias_values_V", "model_parameters", "sweep")),
            "Unsupported experiment format (Plan is not measured data)")
    return "phase2a"


def _authority(manifest, kind):
    if kind not in PRODUCERS:
        return False
    path, _, historical = PRODUCERS[kind]
    hashes = manifest.get("source_sha256")
    if not isinstance(hashes, dict):
        return False
    # Recognised historical producer, or the exact installed producer inspected with this adapter.
    current = hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
    return hashes.get(path) in {historical, current}


def _saved_front(source, kind, manifest, summary, rows, identity_complete):
    filename = "pareto.json" if kind == "grid" else "metrics_input.json"
    front = source.object(filename, optional=True) if kind != "phase2a" else None
    authority = _authority(manifest, kind) if front is not None else False
    ids = None
    if front is not None:
        ids = front.get("candidate_ids" if kind == "grid" else "pareto_ids")
        require(isinstance(ids, list) and all(isinstance(k, str) for k in ids)
                and len(ids) == len(set(ids)), "Malformed saved Pareto member IDs")
        by_id = {r["id"]: r for r in rows}
        require(set(ids) <= set(by_id), "Saved Pareto member is absent from candidate records")
        points = front.get("points")
        require(isinstance(points, list) and all(isinstance(p, dict) for p in points)
                and [p.get("id") for p in points] == ids, "Saved Pareto point IDs disagree")
        if "provisional" in front:
            require(type(front["provisional"]) is bool, "Invalid provisional flag")
        if kind == "grid":
            require(summary.get("pareto_ids") == ids, "Summary and saved Grid front disagree")
            require(all(p == by_id[p["id"]] for p in points), "Grid Pareto point differs from saved row")
        else:
            require(front.get("directions") == OBJECTIVES and front.get("objective_order") == list(OBJECTIVES),
                    "Saved Pareto objective definition differs")
            for point in points:
                row = by_id[point["id"]]
                require(point.get("values") == {k: row.get(k) for k in OBJECTIVES}, "Saved Pareto objectives disagree")
                require(point.get("mask") == {k: finite(row.get(k)) for k in OBJECTIVES}, "Saved Pareto masks disagree")
        require(all(by_id[k].get("optimization_feasible") is True and not by_id[k].get("diagnostic_only") for k in ids),
                "Saved Pareto member is not a feasible candidate")
    completed = summary["completed"] and (kind == "random" or summary.get("execution_success") is True)
    complete = (front is not None and authority and identity_complete and completed
                and (front.get("provisional") is False if kind == "grid" else front.get("provisional") is not True))
    reason = ("no_recorded_front" if front is None else "authority_unconfirmed" if not authority else
              "identity_incomplete" if not identity_complete else "experiment_incomplete" if not completed else
              "front_provisional" if not complete else None)
    return {"saved_front_ids": copy.deepcopy(ids), "source_provisional": front.get("provisional") if front else None,
            "front_completeness": "complete" if complete else "unknown" if front is None or not authority else "incomplete",
            "membership_reason": reason, "authority_confirmed": authority,
            "authority_refs": [reference(filename)] if front else [],
            "authority_scope": "Recognised producer fingerprint and saved-record consistency; not an authenticity signature"}


def _analyses(source, rid, row, detail, parameters, caps, manifest, ledger):
    result, circuits = {}, []
    stages = row.get("analyses")
    if stages is not None:
        require(isinstance(stages, dict) and set(stages) == {"dc", "ac"} and detail.get("analyses") == stages,
                "Candidate analysis records disagree")
    for name, folder in (("dc", "op"), ("ac", "ac")):
        prefix = rid + "/" + folder + "/"
        stage = stages[name] if stages else None
        if stage:
            require(isinstance(stage, dict), "Malformed analysis record")
            require(all(stage.get(k) is None or type(stage[k]) is bool for k in ("attempted", "executed")),
                    "Analysis execution flags must be boolean or null")
            if stage.get("executed") is False:
                require(stage.get("return_code") is None, "Unexecuted analysis cannot have an exit code")
            if detail.get(name):
                require(stage.get("executed") is True and stage.get("measurement_status") in
                        ({"valid", "rejected"} if name == "dc" else {"valid", "diagnostic_only"}),
                        "Saved measurements contradict the analysis execution/status")
        net = source.artifact(prefix + "circuit.cir")
        if net["access_status"] == "available":
            text = source.content(prefix + "circuit.cir")
            circuit = parse_circuit(text)
            require(circuit["parameters"] == parameters and all(close(circuit["capacitances_F"][k], caps[k], absolute=1e-24)
                                                               for k in caps), "Netlist contradicts saved parameters/capacitances")
            require(bool(re.search(r"(?im)^\.op\s*$" if name == "dc" else r"(?im)^\.ac\s+", text)),
                    "Netlist analysis does not match its stage")
            if name == "ac":
                match = re.search(r"(?im)^\.ac\s+dec\s+(\S+)\s+(\S+)\s+(\S+)\s*$", text)
                sweep = manifest["sweep"]
                expected = [sweep[k] for k in ("points_per_decade", "start_Hz", "stop_Hz")] if isinstance(sweep, dict) else sweep
                require(match is not None and [float(v) for v in match.groups()] == expected
                        and re.search(r"(?im)^VGATE\s+g\s+0\s+DC\s+\{VBIAS\}\s+AC\s+1\s*$", text),
                        "AC sweep or excitation contradicts the saved configuration")
            circuits.append(circuit)
        execution = source.object(prefix + "execution.json", optional=True)
        matches = ([a for a in ledger["attempts"] if a.get("point_id") == rid and a.get("analysis") == name
                    and a.get("scope", "candidate") == "candidate"] if ledger else [])
        require(len(matches) <= 1, "Repeated analysis attempts need separate source identities")
        attempt = matches[0] if matches else None
        if attempt:
            require(attempt.get("process_started") is None or type(attempt["process_started"]) is bool,
                    "Invalid ledger launch flag")
            require(stage is not None and stage.get("executed") == attempt.get("process_started")
                    and stage.get("return_code") == attempt.get("return_code"), "Ledger/analysis disagreement")
            require(stage.get("attempt_id") == attempt.get("attempt_id"), "Ledger attempt identity disagreement")
            if attempt.get("execution_path"):
                require(source.path(attempt["execution_path"]) == source.path(prefix + "execution.json"),
                        "Ledger execution reference mismatch")
        if stage:
            code = stage.get("return_code")
            require(code is None or type(code) is int, "Invalid analysis return code")
            if execution:
                require(execution.get("return_code") == code, "Execution/analysis return codes disagree")
            for filename, path in stage.get("files", {}).items():
                require(source.path(path) == source.path(prefix + filename), "Analysis evidence mapping mismatch")
                source.artifact(path)
            if ledger is not None and stage.get("executed") is True:
                require(attempt is not None, "Confirmed execution absent from saved ledger")
        if execution:
            code = execution.get("return_code")
            require(code is None or type(code) is int, "Invalid execution return code")
            started = execution.get("process_started")
            require(started is None or type(started) is bool, "Invalid execution process_started flag")
            if started is not None and attempt:
                require(started == attempt.get("process_started"), "Execution/ledger process start disagreement")
            if started is not None and stage and stage.get("executed") is not None:
                require(started == stage["executed"], "Execution/stage process start disagreement")
            command = execution.get("command")
            if command is not None:
                require(isinstance(command, list) and len(command) >= 6 and command[1:3] == ["-b", "-ascii"]
                        and source.path(command[3]) == source.path(prefix + "circuit.cir") and command[4] == "-ini"
                        and source.path(command[5]) == source.path(prefix + "LTspice.ini"), "Execution input mapping mismatch")
        else:
            code, started = (stage.get("return_code"), None) if stage else (None, None)
        process_started = attempt.get("process_started") if attempt else started
        for filename in ("circuit.raw", "circuit.log", "stdout.txt", "stderr.txt"):
            source.artifact(prefix + filename)
        if name == "ac":
            source.artifact(prefix + "circuit.op.raw")
        executed = stage.get("executed") if stage else None
        has_measurement = bool(detail.get(name))
        evidence = (("stage", stage, "executed"), ("execution", execution, "process_started"),
                    ("ledger", attempt, "process_started"))
        failure_states = {"failed", "simulation_failed", "measurement_failed", "interface_failed",
                          "interrupted", "timeout", "timed_out", "launch_failed", "cancelled", "canceled"}
        failures = []
        for origin, saved, start_key in evidence:
            if saved is None:
                continue
            saved_code = saved.get("return_code")
            require(saved_code is None or type(saved_code) is int, "Invalid " + origin + " return code")
            failed_field = ("failure" if saved.get("failure") else
                            "return_code" if saved_code is not None and saved_code != 0 else
                            next((k for k in ("state", "completion_state", "measurement_status")
                                  if saved.get(k) in failure_states), None))
            if failed_field:
                failures.append((origin, failed_field))
            if has_measurement:
                require(saved.get(start_key) is not False and failed_field is None,
                        "Saved measurement contradicts explicit " + origin + " execution failure or non-start")
        require(not row.get(name + "_validated") or has_measurement,
                "Validated analysis has no saved measurement")
        if has_measurement:
            require(execution is None or execution.get("return_code") == 0 and not execution.get("failure"),
                    "Saved measurement contradicts failed execution")
            require(attempt is None or attempt.get("return_code") == 0 and attempt.get("state") == "completed",
                    "Saved measurement contradicts failed execution ledger")
        if executed is True or has_measurement:
            require(net["access_status"] == "available", "Measured/executed analysis lacks its necessary netlist")
        attempt_id = attempt.get("attempt_id") if attempt else stage.get("attempt_id") if stage else None
        id_source = "not_recorded" if attempt_id is None else "ledger" if attempt else "stage"
        failure_ref = None
        if failures:
            origin, field = failures[0]
            failure_ref = (reference(rid + "/result.json", "/analyses/" + name + "/" + field) if origin == "stage" else
                           reference(prefix + "execution.json", "/" + field) if origin == "execution" else
                           reference("launch_ledger.json", "/attempts/" + str(ledger["attempts"].index(attempt)) + "/" + field))
        result[name] = {"analysis_type": name, "source_attempted": stage.get("attempted") if stage else None,
                        "process_started": process_started, "source_executed": executed,
                        "completion_state": (attempt.get("state") if attempt else
                                             "failed" if execution and (execution.get("failure") or code is not None and code != 0) else
                                             "completed" if execution and code == 0 else "unknown"),
                        "return_code": code, "measurement_status": stage.get("measurement_status") if stage else "not_recorded",
                        "skip_reason": stage.get("skip_reason") if stage else None,
                        "attempt_id": attempt_id, "attempt_id_source": id_source,
                        "attempt_id_ledger_verified": None if attempt_id is None else bool(attempt),
                        "execution_ref": reference(prefix + "execution.json") if execution else None,
                        "failure_recorded": bool(failures), "failure_ref": failure_ref,
                        "evidence_scope": "Saved execution metadata only; no live observation or RAW parsing"}
    require(not circuits or all(c == circuits[0] for c in circuits), "DC and AC netlists describe different circuits")
    return result, circuits[0] if circuits else None


def _measurements(source, rid, row, detail, parameters, analyses):
    filename = rid + "/result.json"
    dc, ac = detail.get("dc"), detail.get("ac")
    if dc:
        dm, region = dc["measurements"], dc["region"]
        require(type(dc.get("verified")) is bool, "Invalid saved DC verification flag")
        if "checks" in dc:
            require(isinstance(dc["checks"], dict) and all(type(v) is bool for v in dc["checks"].values())
                    and dc["verified"] == all(dc["checks"].values()), "Saved DC checks/verification mismatch")
        require(all(row.get(k) == v for k, v in dm.items()), "Saved DC measurements differ from summary")
        vgs, vds = dm["VG_V"] - dm["VS_V"], dm["VD_V"] - dm["VS_V"]
        vov, margin = vgs - parameters["VTO"], vds - (vgs - parameters["VTO"])
        classified = "unsupported_reverse_bias" if vds < 0 else "cutoff" if vov <= 0 else "saturation" if margin >= 0 else "triode"
        require(close(dm["VGS_V"], vgs) and close(dm["VDS_V"], vds)
                and region["classification"] == row["region"] == classified
                and close(region["threshold_V"], parameters["VTO"])
                and close(region["overdrive_V"], vov) and close(region["saturation_margin_V"], margin)
                and close(row["saturation_margin_V"], margin), "DC quantities or region contradict saved voltages/model")
        if "dc_validated" in row:
            require(row["dc_validated"] == dc["verified"], "Saved DC validation flags disagree")
        power = detail["power"]
        require(close(power["supply_voltage_V"], parameters["VDD"])
                and close(power["supply_power_delivered_W"], -power["supply_voltage_V"] * power["supply_current_into_positive_terminal_A"])
                and power["supply_power_delivered_W"] == row["power_W"], "Saved power arithmetic/summary disagreement")
    else:
        require(row.get("region") is None and all(row.get(k) is None for k in
                ("VG_V", "VD_V", "VS_V", "ID_A", "VGS_V", "VDS_V", "saturation_margin_V", "power_W")),
                "Unmeasured DC contains claimed values or a region")
    if ac:
        validate_ac(ac)
        require(ac.get("gain_definition") == "V(d)/V(g); ideal voltage drive, no resistive output load",
                "Unsupported recorded gain definition")
        first = ac["samples"][0]
        mapping = {"gain_real_V_per_V": "gain_real", "gain_imag_V_per_V": "gain_imag",
                   "gain_magnitude_V_per_V": "magnitude_V_per_V", "gain_dB": "magnitude_dB",
                   "gain_phase_deg": "phase_deg", "reference_frequency_Hz": "frequency_Hz"}
        require(all(row.get(k) == first[v] for k, v in mapping.items())
                and row.get("bandwidth_Hz") == ac["cutoff"]["upper_3dB_Hz"]
                and row.get("bandwidth_status") == ac["cutoff"]["status"], "Saved AC response differs from summary")
        require(not row.get("optimization_feasible") or ac["reference"]["valid"],
                "Feasible candidate has an invalid AC reference")
        comparison = detail.get("ac_bias_comparison")
        if comparison is not None:
            require(isinstance(comparison, dict) and dc is not None, "AC bias comparison lacks DC evidence")
            for key, item in comparison.items():
                require(item["baseline"] == dc["measurements"].get(key)
                        and finite(item["candidate"]) and type(item["unchanged"]) is bool,
                        "AC bias comparison differs from saved DC")
                unchanged = close(item["baseline"], item["candidate"], rel=1e-7,
                                  absolute=1e-12 if key == "ID_A" else 1e-9)
                require(item["unchanged"] == unchanged, "AC bias comparison flag contradicts its values")
                require(not row.get("ac_validated") or unchanged, "Validated AC has a different operating point")
    else:
        require(all(row.get(k) is None for k in MEASUREMENT_UNITS if k.startswith("gain_") or k in
                ("reference_frequency_Hz", "bandwidth_Hz")), "Unmeasured AC contains claimed values")
    result = {}
    for name, unit in MEASUREMENT_UNITS.items():
        value = (dc["region"]["threshold_V"] if name == "VT_V" and dc else
                 dc["region"]["overdrive_V"] if name == "VOV_V" and dc else row.get(name))
        is_ac = name.startswith("gain_") or name in ("reference_frequency_Hz", "bandwidth_Hz")
        upstream = [reference(rid + ("/ac/circuit.raw" if is_ac else "/op/circuit.raw"))]
        method = {"VGS_V": "VG-VS", "VDS_V": "VD-VS", "VOV_V": "VGS-VT", "VT_V": "model_VTO_under_recorded_Level1_conditions",
                  "saturation_margin_V": "VDS-(VGS-VT)", "power_W": "-V(supply)*I(VDD)",
                  "bandwidth_Hz": "first_downward_reference_minus_3dB_crossing"}.get(name, "saved_AC_reference" if is_ac else "LTspice_operating_point")
        reason = "not_found" if name == "bandwidth_Hz" and row.get("bandwidth_status") == "not_found_within_sweep" else "not_measured"
        if is_ac and ac and not ac["reference"]["valid"]:
            reason = "not_applicable" if name in ("gain_dB", "gain_phase_deg") and ac["samples"][0]["magnitude_V_per_V"] == 0 else "invalid"
        pointer = "/dc/region/" + ("threshold_V" if name == "VT_V" else "overdrive_V") if name in ("VT_V", "VOV_V") else "/summary/" + name
        result[name] = quantity(value, unit, "measured" if name in ("VG_V", "VD_V", "VS_V", "ID_A") else "derived",
                                method, [reference(filename, pointer)], upstream, reason=reason,
                                availability="unavailable" if is_ac and ac and not ac["reference"]["valid"] else None)
    return result


def _load_experiment(directory, *, workspace):
    """Read one explicit experiment. Return new dictionaries; never repair source files."""
    source = _Source(directory, workspace)
    manifest, summary = source.object("manifest.json"), source.object("summary.json")
    kind = _format(manifest)
    require(type(summary.get("completed")) is bool, "Missing experiment completion status")
    evaluations = source.object("evaluations.json") if kind == "random" else None
    if evaluations is not None:
        require(evaluations.get("schema") == manifest["schema"] and isinstance(evaluations.get("records"), list),
                "Malformed Random evaluations")
    entries = evaluations["records"] if evaluations is not None else None
    rows = [e["row"] for e in entries] if entries is not None else summary.get("rows")
    require(isinstance(rows, list) and all(isinstance(r, dict) for r in rows), "Malformed saved rows")
    expected_counts = {k: v for k, v in summary.get("counts", {}).items() if v}
    require(dict(Counter(r.get("status") for r in rows)) == expected_counts, "Summary status counts disagree")
    if kind == "grid":
        candidates = manifest.get("candidates")
        require(isinstance(candidates, list) and len({c["id"] for c in candidates}) == len(candidates), "Grid candidate identities are incomplete")
        by_id = {r.get("id"): r for r in rows}
        require(all(c["id"] in by_id and all(by_id[c["id"]].get(k) == v for k, v in c.items()) for c in candidates),
                "Grid manifest and candidate records disagree")
        identity_complete = len(candidates) == len(rows) == summary.get("candidate_count")
    elif kind == "random":
        require(type(manifest.get("candidate_limit")) is int and manifest["candidate_limit"] > 0,
                "Invalid Random candidate limit")
        require(summary.get("candidate_evaluations") == len(rows) and summary.get("candidate_limit") == manifest.get("candidate_limit"),
                "Random candidate counts disagree")
        identity_complete = len(rows) == manifest["candidate_limit"]
    else:
        expected = Counter(("RD", v) for v in manifest["rd_values_ohm"])
        expected.update(("VBIAS", v) for v in manifest["vbias_values_V"])
        observed = Counter((r.get("sweep_variable"), r.get("RD_ohm") if r.get("sweep_variable") == "RD" else r.get("VBIAS_V")) for r in rows)
        identity_complete = expected == observed
    require(not summary["completed"] or identity_complete, "Completed experiment has an incomplete record universe")
    if kind != "phase2a":
        require(len({r.get("id") for r in rows}) == len(rows), "Duplicate candidate identity")
        require(summary.get("feasible_count") == sum(r.get("optimization_feasible") is True for r in rows),
                "Summary feasible count differs from saved flags")
        for row in rows:
            require(all(type(row.get(k)) is bool for k in ("dc_validated", "ac_validated", "optimization_feasible", "diagnostic_only")),
                    "Invalid saved engineering flags")
            assessed = feasibility(row)
            require(all(row.get(k) == assessed[k] for k in ("optimization_feasible", "objectives", "exclusion_reasons")),
                    "CV-01 feasibility inconsistency in saved candidate")
    front = _saved_front(source, kind, manifest, summary, rows, identity_complete)
    ledger = (source.object("launch_ledger.json", optional=True)
              if kind != "phase2a" or source.path("launch_ledger.json").is_file() else None)
    if ledger is not None:
        require(isinstance(ledger.get("attempts"), list) and all(isinstance(a, dict) for a in ledger["attempts"]), "Malformed execution ledger")
    records, seen = [], set()
    for index, row in enumerate(rows):
        require(row.get("status") in STATUSES and row.get("region") in REGIONS, "Unsupported saved status/region")
        location = row.get("result_directory")
        require(isinstance(location, str), "Missing source record identity")
        point = source.path(location)
        rid = point.relative_to(source.root).as_posix()
        require("/" not in rid and rid not in seen and bool(re.fullmatch(r"(?:candidate|rd|vbias)_\d{3}", rid)),
                "Duplicate or unsupported stable record identity")
        seen.add(rid)
        if kind != "phase2a":
            require(row.get("id") == rid, "Candidate identity differs from source directory")
        detail = source.object(rid + "/result.json")
        require({k: v for k, v in row.items() if k != "sweep_variable"} ==
                {k: v for k, v in detail.get("summary", {}).items() if k != "sweep_variable"}, "Summary and candidate result disagree")
        parameters, caps = detail["parameters"], detail["capacitances_F"]
        require(set(parameters) == set(PARAM_UNITS) and all(finite(v) for v in parameters.values()), "Invalid saved circuit parameters")
        require(all(parameters[k] > 0 for k in ("VDD", "RD", "KP", "W", "L")) and parameters["LAMBDA"] >= 0,
                "Unsupported historical model parameter domain")
        if "VTO_V" in row:
            require(finite(row["VTO_V"]) and row["VTO_V"] == parameters["VTO"], "Saved model threshold mismatch")
        require(set(caps) == {"cgs", "cgd", "cdb"} and all(finite(v) and v >= 0 for v in caps.values())
                and caps == manifest.get("capacitances_F"), "Saved capacitance configuration disagrees")
        require(parameters["RD"] == row.get("RD_ohm") and parameters["VBIAS"] == row.get("VBIAS_V"), "Candidate parameters disagree")
        if "model_parameters" in manifest:
            require(all(parameters.get(k) == v for k, v in manifest["model_parameters"].items() if k not in ("RD", "VBIAS")), "Fixed historical parameters disagree")
        if kind == "phase2a":
            variable = row.get("sweep_variable")
            fixed = "VBIAS" if variable == "RD" else "RD"
            require(variable in ("RD", "VBIAS") and parameters[fixed] == manifest["model_parameters"][fixed],
                    "Independent sweep changed its held parameter")
        observation = None
        if entries is not None:
            entry = entries[index]
            require(entry["candidate"] == {"id": rid, "RD_ohm": parameters["RD"], "VBIAS_V": parameters["VBIAS"]}
                    and entry.get("evaluation_index") == index + 1, "Random identity or proposal mismatch")
            observation = entry.get("observation")
            require(isinstance(observation, dict) and observation.get("values") == {k: row.get(k) for k in OBJECTIVES}
                    and set(observation.get("mask", {})) == set(OBJECTIVES), "Invalid recorded observation")
            require(all(type(observation["mask"][k]) is bool and observation["mask"][k] == finite(row.get(k)) for k in OBJECTIVES),
                    "Objective values and original masks disagree")
            require(observation.get("units") == {k: MEASUREMENT_UNITS[k] for k in OBJECTIVES},
                    "Original objective units disagree with their definitions")
        analyses, circuit = _analyses(source, rid, row, detail, parameters, caps, manifest, ledger)
        measurements = _measurements(source, rid, row, detail, parameters, analyses)
        inputs = {k: quantity(v, PARAM_UNITS[k], "input", "saved_netlist_parameter", [reference(rid + "/result.json", "/parameters/" + k)])
                  for k, v in parameters.items()}
        inputs.update({k: quantity(v, "F", "input", "fixed_external_capacitance", [reference(rid + "/result.json", "/capacitances_F/" + k)]) for k, v in caps.items()})
        ids = front["saved_front_ids"]
        contains = rid in ids if ids is not None else None
        known = front["front_completeness"] == "complete"
        ac = detail.get("ac")
        usage = "diagnostic" if ac and (row["status"] != "valid" or row["region"] != "saturation"
                or row.get("ac_validated") is False or row.get("diagnostic_only")
                or not ac["reference"]["valid"]) else "engineering" if ac else "not_measured"
        records.append({"identity": {"experiment_id": source.id, "record_id": rid,
                                     "candidate_id": row.get("id") if kind != "phase2a" else None},
                        "circuit": {"inputs": inputs, "recorded_netlist": circuit,
                                    "netlist_status": "checked" if circuit else "not_executed_or_missing",
                                    "capacitance_provenance": manifest.get("capacitance_note")},
                        "analyses": analyses, "measurements": measurements,
                        "engineering": {"source_status": row["status"], "region": row["region"],
                                        "dc_validity": row.get("dc_validated"), "ac_validity": row.get("ac_validated"),
                                        "bandwidth_status": row.get("bandwidth_status"),
                                        "source_diagnostic_only": row.get("diagnostic_only"), "display_usage": usage,
                                        "interpretation_origin": "adapter", "exclusion_reasons": copy.deepcopy(row.get("exclusion_reasons"))},
                        "optimisation": {"feasibility": row.get("optimization_feasible"),
                                         "source_observation": copy.deepcopy(observation),
                                         "display_availability": {k: measurements[k]["availability"] == "available" for k in OBJECTIVES},
                                         "pareto": {"lookup_in_saved_ids": contains, "membership": contains if known else None,
                                                    "membership_reason": front["membership_reason"], "scope": source.id}},
                        "ac_response": copy.deepcopy(ac),
                        "integrity": {"status": "consistent", "scope": "Saved JSON/netlist/execution consistency; not RAW physical validation"},
                        "evidence": []})
    # References are experiment-relative. Each record receives only shared and its own artifacts.
    for record in records:
        prefix = record["identity"]["record_id"] + "/"
        record["evidence"] = copy.deepcopy([a for k, a in source.artifacts.items() if "/" not in k or k.startswith(prefix)])
    experiment = {"experiment_id": source.id, "source_format": kind,
                  "evidence_kind": manifest.get("evidence_kind", "not_recorded"), "seed": manifest.get("seed"),
                  "identity_completeness": "complete" if identity_complete else "incomplete",
                  "evaluation_completed": summary["completed"], "execution_success": summary.get("execution_success"),
                  "record_ids": [r["identity"]["record_id"] for r in records],
                  "budget": copy.deepcopy(ledger.get("totals")) if ledger else None, **front}
    return validate_dataset({"schema": SCHEMA, "experiments": [experiment], "records": records})


def load_experiment(directory, *, workspace=ROOT):
    """Read one explicit experiment, rejecting malformed sources without repairs or writes."""
    try:
        return _load_experiment(directory, workspace=workspace)
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError) as error:
        raise ContractError("Malformed or incomplete saved experiment structure") from error


def load_dataset(directories, *, workspace=ROOT):
    """Combine explicit experiments, preserving each saved front's scope and row order."""
    result = {"schema": SCHEMA, "experiments": [], "records": []}
    for directory in directories:
        data = load_experiment(directory, workspace=workspace)
        result["experiments"].extend(data["experiments"])
        result["records"].extend(data["records"])
    return validate_dataset(result)

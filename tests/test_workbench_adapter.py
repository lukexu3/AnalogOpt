"""WP1 read-only contracts. Fixtures are synthetic; never LTspice measurements."""

import copy
import hashlib
import json
import math
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from optimization import OBJECTIVES, feasibility
from workbench_adapter import PRODUCERS, load_dataset, load_experiment
from workbench_schema import ContractError, validate_dataset


SOURCE = (Path(__file__).resolve().parents[1] / "circuits/common_source_op.cir").read_text(encoding="utf-8")
PARAMETERS = {"VDD": 5., "VBIAS": 2., "RD": 2000., "VTO": 1., "KP": .001,
              "LAMBDA": .02, "W": 1e-5, "L": 1e-5}


def response(mode="found"):
    """Small explicit plateau/crossing, flat, zero or rising diagnostic response."""
    magnitudes = {"found": [2, 2, 2, 1, .5], "missing": [2] * 5,
                  "zero": [0] * 5, "rising": [.1, .2, .5, .8, 1]}[mode]
    samples = []
    for frequency, magnitude in zip([1, 2, 10, 100, 1000], magnitudes):
        gain = -magnitude
        samples.append({"frequency_Hz": frequency, "gain_real": gain, "gain_imag": 0.,
                        "magnitude_V_per_V": magnitude, "magnitude_dB": 20 * math.log10(magnitude) if magnitude else None,
                        "phase_deg": 180. if magnitude else None, "input_real_V": 1., "input_imag_V": 0.,
                        "output_real_V": gain, "output_imag_V": 0.})
    valid = mode in ("found", "missing")
    first = samples[0]
    ref = {k: first[k] for k in ("frequency_Hz", "magnitude_V_per_V", "magnitude_dB", "phase_deg")}
    ref["valid"] = valid
    cutoff = {"upper_3dB_Hz": None, "status": "reference_unavailable", "drop_dB": 3.0}
    if valid:
        cutoff.update(status="not_found_within_sweep", target_dB=first["magnitude_dB"] - 3)
    if mode == "found":
        cutoff.update(status="found", upper_3dB_Hz=10 ** (1 + 3 / first["magnitude_dB"]),
                      bracket_Hz=[10, 100], interpolation="Linear dB versus log10 frequency")
    return {"gain_definition": "V(d)/V(g); ideal voltage drive, no resistive output load",
            "reference": ref, "cutoff": cutoff, "samples": samples,
            "phase_convention": "Principal phase in degrees (-180 to +180); not unwrapped"}


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="wp1_synthetic_")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.guard = patch("subprocess.Popen", side_effect=AssertionError("WP1 cannot start processes"))
        self.guard.start()
        self.addCleanup(self.guard.stop)

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, allow_nan=False), encoding="utf-8")

    def read(self, path):
        return json.loads(path.read_text(encoding="utf-8"))

    def fixture(self, kind="random", outcomes=("valid",), *, completed=True, name="synthetic_run", seed=0):
        root = self.root / name
        root.mkdir(parents=True)
        caps = dict.fromkeys(("cgs", "cgd", "cdb"), 1e-12)
        manifest = {"evidence_kind": "synthetic_fixture", "capacitances_F": caps,
                    "capacitance_note": "Synthetic educational fixture, not simulator evidence",
                    "sweep": [1, 1, 1000], "source_sha256": {}}
        if kind == "random":
            manifest.update(schema="analogopt.part3b.v1", method="uniform_random_continuous", seed=seed,
                            candidate_limit=len(outcomes))
        elif kind == "grid":
            manifest.update(method="deterministic full grid with exact Pareto dominance", candidates=[])
        else:
            self.assertEqual(len(outcomes), 2)
            manifest.update(model_parameters=PARAMETERS, rd_values_ohm=[2000.], vbias_values_V=[2.5],
                            sweep={"points_per_decade": 1, "start_Hz": 1, "stop_Hz": 1000})
        if kind in PRODUCERS:
            manifest["source_sha256"][PRODUCERS[kind][0]] = PRODUCERS[kind][2]
        rows, records, attempts = [], [], []
        for index, outcome in enumerate(outcomes):
            rid = ("rd_000" if index == 0 else "vbias_000") if kind == "phase2a" else f"candidate_{index:03d}"
            params = dict(PARAMETERS)
            if kind == "phase2a" and index:
                params["VBIAS"] = 2.5
            elif index:
                params["RD"] = 8000.
            if outcome == "cutoff":
                params["VBIAS"] = .8
            point = root / rid
            point.mkdir()
            candidate = {"id": rid, "RD_ohm": params["RD"], "VBIAS_V": params["VBIAS"]}
            if kind == "grid":
                manifest["candidates"].append(candidate)
            row = {**candidate, "result_directory": str(point) if kind == "phase2a" else rid,
                   "status": "valid", "region": "saturation", "reason": "", "VTO_V": 1.,
                   "bandwidth_status": "not_measured", **dict.fromkeys([
                       "VG_V", "VD_V", "VS_V", "ID_A", "VGS_V", "VDS_V", "saturation_margin_V",
                       "gain_real_V_per_V", "gain_imag_V_per_V", "gain_magnitude_V_per_V", "gain_dB",
                       "gain_phase_deg", "reference_frequency_Hz", "bandwidth_Hz", "power_W"])}
            if kind == "phase2a":
                del row["id"]
            else:
                row.update(dc_validated=outcome not in ("triode", "cutoff", "budget"),
                           ac_validated=outcome not in ("triode", "cutoff", "budget"), diagnostic_only=False)
            detail = {"parameters": params, "capacitances_F": caps}
            if outcome == "budget":
                row.update(status="budget_exhausted", region=None)
            else:
                vd = .5 if outcome == "triode" else 5. if outcome == "cutoff" else 4.
                vg, current = params["VBIAS"], (5 - vd) / params["RD"]
                reg = "triode" if outcome == "triode" else "cutoff" if outcome == "cutoff" else "saturation"
                row.update(VG_V=vg, VD_V=vd, VS_V=0., ID_A=current, VGS_V=vg, VDS_V=vd,
                           saturation_margin_V=vd-(vg-1), power_W=5*current, region=reg,
                           status="invalid_region" if reg != "saturation" else "valid")
                detail["dc"] = {"measurements": {k: row[k] for k in ("VG_V", "VD_V", "VS_V", "ID_A", "VGS_V", "VDS_V")},
                                "region": {"classification": reg, "threshold_V": 1., "overdrive_V": vg-1,
                                           "saturation_margin_V": row["saturation_margin_V"]},
                                "verified": reg == "saturation"}
                detail["power"] = {"supply_voltage_V": 5., "supply_current_into_positive_terminal_A": -current,
                                   "supply_power_delivered_W": 5*current}
            has_ac = outcome != "budget" and (kind == "phase2a" or outcome not in ("triode", "cutoff"))
            if has_ac:
                mode = "missing" if outcome == "missing" else "zero" if outcome == "cutoff" else "found"
                ac = detail["ac"] = response(mode)
                row.update({k: ac["samples"][0][v] for k, v in {
                    "gain_real_V_per_V": "gain_real", "gain_imag_V_per_V": "gain_imag",
                    "gain_magnitude_V_per_V": "magnitude_V_per_V", "gain_dB": "magnitude_dB",
                    "gain_phase_deg": "phase_deg", "reference_frequency_Hz": "frequency_Hz"}.items()})
                row.update(bandwidth_Hz=ac["cutoff"]["upper_3dB_Hz"], bandwidth_status=ac["cutoff"]["status"])
            elif outcome != "budget":
                row["bandwidth_status"] = "not_measured_dc_rejected"
            stages = {}
            for analysis, folder in (("dc", "op"), ("ac", "ac")):
                executed = outcome != "budget" and (analysis == "dc" or has_ac)
                stage = {"attempted": analysis == "dc" or executed, "executed": executed,
                         "return_code": 0 if executed else None, "attempt_id": None, "files": {},
                         "skip_reason": None if executed else "synthetic skip", "failure": None,
                         "measurement_status": ("rejected" if analysis == "dc" and outcome in ("triode", "cutoff") else "valid") if executed else "not_run"}
                if executed:
                    directory = point / folder
                    directory.mkdir()
                    text = SOURCE
                    text = text.replace("VBIAS=2", f"VBIAS={params['VBIAS']}").replace("RD=2000", f"RD={params['RD']}")
                    caps_text = "\n".join(f"C_c{k} {a} {b} 1e-12" for k, a, b in (("gs", "g", "s"), ("gd", "g", "d"), ("db", "d", "s")))
                    text = text.replace(".op", caps_text + "\n" + (".ac dec 1 1 1000" if analysis == "ac" else ".op"))
                    if analysis == "ac":
                        text = text.replace("VGATE g 0 DC {VBIAS}", "VGATE g 0 DC {VBIAS} AC 1")
                    (directory / "circuit.cir").write_text(text, encoding="utf-8")
                    for filename in ("circuit.raw", "circuit.log", "circuit.op.raw"):
                        (directory / filename).write_text("SYNTHETIC FIXTURE, not LTspice output", encoding="utf-8")
                    self.write(directory / "execution.json", {"process_started": True, "return_code": 0, "failure": None})
                    stage["attempt_id"] = len(attempts)+1
                    for filename in ("circuit.cir", "circuit.raw", "circuit.log", "execution.json"):
                        stage["files"][filename] = f"{rid}/{folder}/{filename}"
                    attempts.append({"attempt_id": stage["attempt_id"], "scope": "candidate", "point_id": rid,
                                     "analysis": analysis, "process_started": True, "return_code": 0, "state": "completed",
                                     "execution_path": f"{rid}/{folder}/execution.json"})
                stages[analysis] = stage
            if kind != "phase2a":
                row["analyses"] = detail["analyses"] = stages
                row.update(feasibility(row))
            detail["summary"] = copy.deepcopy(row)
            self.write(point / "result.json", detail)
            if kind == "phase2a":
                row["sweep_variable"] = "RD" if index == 0 else "VBIAS"
            rows.append(row)
            obs = {"values": {k: row.get(k) for k in OBJECTIVES}, "mask": {k: row.get(k) is not None for k in OBJECTIVES},
                   "units": {"gain_magnitude_V_per_V": "V/V", "bandwidth_Hz": "Hz", "power_W": "W"}}
            records.append({"evaluation_index": index+1, "candidate": candidate, "row": row, "observation": obs})
        if kind == "phase2a":
            manifest["rd_values_ohm"] = [r["RD_ohm"] for r in rows if r["sweep_variable"] == "RD"]
            manifest["vbias_values_V"] = [r["VBIAS_V"] for r in rows if r["sweep_variable"] == "VBIAS"]
        self.write(root / "manifest.json", manifest)
        summary = {"completed": completed, "counts": dict(__import__('collections').Counter(r["status"] for r in rows))}
        if kind != "random":
            summary.update(rows=rows, execution_success=completed)
        if kind != "phase2a":
            feasible = [r for r in rows if r["optimization_feasible"]]
            summary.update(feasible_count=len(feasible), candidate_count=len(rows), candidate_evaluations=len(rows), candidate_limit=len(rows))
            self.write(root / "launch_ledger.json", {"totals": {"reserved_attempts": len(attempts)}, "attempts": attempts})
            ids = [r["id"] for r in feasible]
            if kind == "grid":
                summary["pareto_ids"] = ids
                self.write(root / "pareto.json", {"candidate_ids": ids, "points": feasible, "provisional": not completed})
            else:
                self.write(root / "evaluations.json", {"schema": manifest["schema"], "records": records})
                self.write(root / "metrics_input.json", {"pareto_ids": ids,
                           "points": [{"id": q["candidate"]["id"], **q["observation"]} for q in records if q["row"]["optimization_feasible"]],
                           "directions": OBJECTIVES, "objective_order": list(OBJECTIVES)})
        self.write(root / "summary.json", summary)
        return root

    def load(self, root):
        return load_experiment(root, workspace=self.root)

    def update_row(self, root, rid, **changes):
        detail = self.read(root / rid / "result.json")
        detail["summary"].update(changes)
        if "analyses" in changes:
            detail["analyses"] = copy.deepcopy(changes["analyses"])
        self.write(root / rid / "result.json", detail)
        p = root / "evaluations.json"
        if p.exists():
            data = self.read(p)
            next(r for r in data["records"] if r["candidate"]["id"] == rid)["row"].update(changes)
        else:
            p = root / "summary.json"
            data = self.read(p)
            next(r for r in data["rows"] if r.get("id") == rid)["row"].update(changes)
        self.write(p, data)

    def test_complete_random_preserves_values_original_mask_and_front(self):
        d = self.load(self.fixture(outcomes=("valid", "triode")))
        self.assertEqual([r["optimisation"]["pareto"]["membership"] for r in d["records"]], [True, False])
        record = d["records"][0]
        self.assertEqual(record["ac_response"]["samples"], response()["samples"])
        self.assertTrue(record["optimisation"]["source_observation"]["mask"]["bandwidth_Hz"])
        self.assertEqual(record["measurements"]["VT_V"]["value_kind"], "derived")

    def test_incomplete_random_has_complete_identity_and_two_unknown_memberships(self):
        d = self.load(self.fixture(outcomes=("triode", "budget"), completed=False))
        exp = d["experiments"][0]
        self.assertEqual(exp["identity_completeness"], "complete")
        self.assertFalse(exp["evaluation_completed"])
        self.assertEqual([r["optimisation"]["pareto"]["membership"] for r in d["records"]], [None, None])
        budget = d["records"][1]
        self.assertTrue(budget["analyses"]["dc"]["source_attempted"])
        self.assertFalse(budget["analyses"]["dc"]["source_executed"])
        self.assertIsNone(budget["analyses"]["dc"]["process_started"])
        self.assertIsNone(budget["circuit"]["recorded_netlist"])
        self.assertIsNone(budget["measurements"]["VG_V"]["value"])

    def test_phase2a_preserves_diagnostic_ac_without_inventing_original_flags(self):
        d = self.load(self.fixture("phase2a", ("valid", "triode")))
        record = d["records"][1]
        self.assertEqual(record["identity"]["record_id"], "vbias_000")
        self.assertIsNone(record["identity"]["candidate_id"])
        self.assertEqual(record["engineering"]["display_usage"], "diagnostic")
        self.assertIsNone(record["engineering"]["source_diagnostic_only"])
        self.assertIsNone(record["optimisation"]["source_observation"])
        self.assertIsNone(record["optimisation"]["feasibility"])
        self.assertIsNone(record["optimisation"]["pareto"]["membership"])
        self.assertIsNotNone(record["ac_response"])

    def test_grid_valid_but_missing_bandwidth_is_not_feasible(self):
        r = self.load(self.fixture("grid", ("missing",)))["records"][0]
        self.assertFalse(r["optimisation"]["feasibility"])
        self.assertIsNone(r["measurements"]["bandwidth_Hz"]["value"])
        self.assertEqual(r["measurements"]["bandwidth_Hz"]["missing_reason"], "not_found")
        self.assertFalse(r["optimisation"]["pareto"]["membership"])

    def test_dc_rejected_has_actual_power_but_no_ac(self):
        r = self.load(self.fixture(outcomes=("triode",)))["records"][0]
        self.assertIsNotNone(r["measurements"]["power_W"]["value"])
        self.assertIsNone(r["ac_response"])
        self.assertEqual(r["optimisation"]["source_observation"]["mask"]["power_W"], True)
        self.assertFalse(r["optimisation"]["feasibility"])

    def test_missing_raw_does_not_erase_saved_measurements(self):
        root = self.fixture()
        (root / "candidate_000/ac/circuit.raw").unlink()
        d = self.load(root)["records"][0]
        self.assertEqual(d["measurements"]["gain_magnitude_V_per_V"]["availability"], "available")
        self.assertEqual(next(a for a in d["evidence"] if a["artifact_id"] == "candidate_000/ac/circuit.raw")["access_status"], "missing")

    def test_missing_front_or_unrecognised_producer_is_unknown(self):
        root = self.fixture()
        m = self.read(root / "manifest.json")
        m["source_sha256"] = {}
        self.write(root / "manifest.json", m)
        self.assertIsNone(self.load(root)["records"][0]["optimisation"]["pareto"]["membership"])
        (root / "metrics_input.json").unlink()
        self.assertEqual(self.load(root)["experiments"][0]["membership_reason"], "no_recorded_front")

    def test_provisional_grid_does_not_give_known_membership(self):
        root = self.fixture("grid")
        p = self.read(root / "pareto.json")
        p["provisional"] = True
        self.write(root / "pareto.json", p)
        self.assertIsNone(self.load(root)["records"][0]["optimisation"]["pareto"]["membership"])

    def test_canonical_schema_cannot_claim_front_membership_from_objectives(self):
        root = self.fixture()
        (root / "metrics_input.json").unlink()
        self.assertIsNone(self.load(root)["records"][0]["optimisation"]["pareto"]["membership"])

    def test_no_pareto_or_simulator_calls_and_inputs_are_unchanged(self):
        root = self.fixture()
        before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file()}
        with patch("optimization.pareto_front", side_effect=AssertionError("No ranking")):
            self.load(root)
        self.assertEqual(before, {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file()})

    def test_same_named_candidates_in_different_experiments_are_distinct(self):
        a, b = self.fixture(name="seed0"), self.fixture(name="seed2", seed=2)
        d = load_dataset([a, b], workspace=self.root)
        self.assertEqual(len(d["records"]), 2)
        self.assertNotEqual(d["records"][0]["identity"], d["records"][1]["identity"])

    def test_repeated_experiment_is_rejected(self):
        root = self.fixture()
        with self.assertRaisesRegex(ContractError, "Duplicate experiment"):
            load_dataset([root, root], workspace=self.root)

    def test_record_identity_survives_row_order_and_relocation(self):
        root = self.fixture("grid", ("valid", "triode"))
        s = self.read(root / "summary.json")
        s["rows"].reverse()
        self.write(root / "summary.json", s)
        original = {r["identity"]["record_id"] for r in self.load(root)["records"]}
        moved = self.root / "moved" / root.name
        shutil.copytree(root, moved)
        self.assertEqual(original, {r["identity"]["record_id"] for r in self.load(moved)["records"]})

    def test_schema_and_output_are_deterministic_and_not_an_export(self):
        root = self.fixture()
        self.assertEqual(self.load(root), self.load(root))
        encoded = json.dumps(self.load(root), allow_nan=False)
        self.assertNotIn(str(self.root), encoded)
        self.assertTrue(all(a["public_copy_ref"] is None for a in self.load(root)["records"][0]["evidence"]))

    def test_netlist_parameter_contradiction_is_rejected(self):
        root = self.fixture()
        p = root / "candidate_000/op/circuit.cir"
        p.write_text(p.read_text().replace("RD=2000.0", "RD=3000"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Netlist contradicts"):
            self.load(root)

    def test_missing_required_netlist_is_not_reconstructed_from_defaults(self):
        root = self.fixture()
        (root / "candidate_000/op/circuit.cir").unlink()
        with self.assertRaisesRegex(ContractError, "necessary netlist"):
            self.load(root)

    def test_summary_disagreement_is_rejected(self):
        root = self.fixture()
        p = root / "candidate_000/result.json"
        d = self.read(p)
        d["summary"]["VD_V"] = 3
        self.write(p, d)
        with self.assertRaisesRegex(ContractError, "Summary and candidate"):
            self.load(root)

    def test_feasible_missing_bandwidth_counterexample_is_rejected(self):
        root = self.fixture(outcomes=("missing",))
        self.update_row(root, "candidate_000", optimization_feasible=True)
        s = self.read(root / "summary.json")
        s["feasible_count"] = 1
        self.write(root / "summary.json", s)
        with self.assertRaisesRegex(ContractError, "CV-01"):
            self.load(root)

    def test_original_mask_cannot_invent_bandwidth(self):
        root = self.fixture(outcomes=("missing",))
        d = self.read(root / "evaluations.json")
        d["records"][0]["observation"]["mask"]["bandwidth_Hz"] = True
        self.write(root / "evaluations.json", d)
        with self.assertRaisesRegex(ContractError, "masks disagree"):
            self.load(root)

    def test_bad_ac_data_is_rejected_without_repair(self):
        root = self.fixture()
        p = root / "candidate_000/result.json"
        d = self.read(p)
        d["ac"]["samples"][2]["frequency_Hz"] = 2
        self.write(p, d)
        before = p.read_bytes()
        with self.assertRaisesRegex(ContractError, "strictly increasing"):
            self.load(root)
        self.assertEqual(p.read_bytes(), before)

    def test_pareto_id_not_in_record_universe_is_rejected(self):
        root = self.fixture()
        d = self.read(root / "metrics_input.json")
        d["pareto_ids"].append("candidate_999")
        self.write(root / "metrics_input.json", d)
        with self.assertRaisesRegex(ContractError, "absent"):
            self.load(root)

    def test_grid_pareto_points_cannot_disagree_with_saved_rows(self):
        root = self.fixture("grid")
        d = self.read(root / "pareto.json")
        d["points"][0]["power_W"] *= 2
        self.write(root / "pareto.json", d)
        with self.assertRaisesRegex(ContractError, "Pareto point differs"):
            self.load(root)

    def test_paths_cannot_escape_experiment_or_workspace(self):
        root = self.fixture()
        with self.assertRaises(ContractError):
            load_experiment(root, workspace=root / "not_parent")
        self.update_row(root, "candidate_000", result_directory="../outside")
        with self.assertRaisesRegex(ContractError, "escapes"):
            self.load(root)

    def test_duplicate_json_keys_and_nonfinite_values_fail_closed(self):
        root = self.fixture()
        p = root / "manifest.json"
        original = p.read_text()
        p.write_text('{"seed":0,"seed":1}', encoding="utf-8")
        with self.assertRaisesRegex(ContractError, "Duplicate JSON"):
            self.load(root)
        p.write_text(original[:-1] + ',"invalid":1e999}', encoding="utf-8")
        with self.assertRaisesRegex(ContractError, "Nonfinite"):
            self.load(root)

    def test_plan_is_not_a_measured_experiment(self):
        root = self.root / "plan"
        self.write(root / "manifest.json", {"schema": "analogopt.part3b.plan.v1"})
        self.write(root / "summary.json", {"completed": True})
        with self.assertRaisesRegex(ContractError, "Plan"):
            self.load(root)

    def test_legacy_exit_code_alone_does_not_invent_a_confirmed_launch(self):
        root = self.fixture()
        (root / "launch_ledger.json").unlink()
        for stage in ("op", "ac"):
            self.write(root / "candidate_000" / stage / "execution.json", {"return_code": 0, "failure": None})
        r = self.load(root)["records"][0]
        self.assertIsNone(r["analyses"]["dc"]["process_started"])
        self.assertEqual(r["analyses"]["dc"]["completion_state"], "completed")

    def test_execution_and_ledger_launch_flags_cannot_disagree(self):
        root = self.fixture()
        self.write(root / "candidate_000/op/execution.json", {"process_started": False, "return_code": 0})
        with self.assertRaisesRegex(ContractError, "process start disagreement"):
            self.load(root)

    def test_invalid_ac_reference_preserves_finite_recorded_gain_as_unavailable(self):
        root = self.fixture("phase2a", ("valid", "triode"))
        path = root / "vbias_000/result.json"
        detail = self.read(path)
        ac = detail["ac"] = response("rising")
        fields = {"gain_real_V_per_V": "gain_real", "gain_imag_V_per_V": "gain_imag",
                  "gain_magnitude_V_per_V": "magnitude_V_per_V", "gain_dB": "magnitude_dB",
                  "gain_phase_deg": "phase_deg", "reference_frequency_Hz": "frequency_Hz"}
        detail["summary"].update({k: ac["samples"][0][v] for k, v in fields.items()})
        detail["summary"].update(bandwidth_Hz=None, bandwidth_status="reference_unavailable")
        self.write(path, detail)
        summary = self.read(root / "summary.json")
        summary["rows"][1].update(detail["summary"])
        self.write(root / "summary.json", summary)
        r = self.load(root)["records"][1]
        self.assertEqual(r["measurements"]["gain_magnitude_V_per_V"]["value"], .1)
        self.assertEqual(r["measurements"]["gain_magnitude_V_per_V"]["availability"], "unavailable")
        self.assertEqual(r["ac_response"]["samples"], ac["samples"])

    def test_zero_diagnostic_reference_keeps_legitimate_null_fields(self):
        r = self.load(self.fixture("phase2a", ("valid", "cutoff")))["records"][1]
        self.assertIsNone(r["measurements"]["gain_dB"]["value"])
        self.assertEqual(r["measurements"]["gain_dB"]["missing_reason"], "not_applicable")
        self.assertEqual(r["ac_response"]["samples"][0]["magnitude_V_per_V"], 0)

    def test_false_feasibility_cannot_hide_complete_valid_objectives(self):
        root = self.fixture()
        self.update_row(root, "candidate_000", optimization_feasible=False)
        summary = self.read(root / "summary.json")
        summary["feasible_count"] = 0
        self.write(root / "summary.json", summary)
        with self.assertRaisesRegex(ContractError, "CV-01"):
            self.load(root)

    def test_canonical_consumer_cannot_promote_incomplete_front(self):
        d = self.load(self.fixture(outcomes=("triode", "budget"), completed=False))
        d["experiments"][0]["front_completeness"] = "complete"
        with self.assertRaisesRegex(ContractError, "completion"):
            validate_dataset(d)

    def test_canonical_consumer_cannot_change_mask_or_merge_pareto_scope(self):
        d = self.load(self.fixture())
        wrong = copy.deepcopy(d)
        wrong["records"][0]["optimisation"]["source_observation"]["mask"]["power_W"] = False
        with self.assertRaisesRegex(ContractError, "observation"):
            validate_dataset(wrong)
        d["records"][0]["optimisation"]["pareto"]["scope"] = "other_seed"
        with self.assertRaisesRegex(ContractError, "scope"):
            validate_dataset(d)

    def test_canonical_consumer_cannot_change_units_or_identity_universe(self):
        d = self.load(self.fixture())
        wrong = copy.deepcopy(d)
        wrong["records"][0]["measurements"]["power_W"]["unit"] = "mW"
        with self.assertRaisesRegex(ContractError, "unit"):
            validate_dataset(wrong)
        d["experiments"][0]["record_ids"] = []
        with self.assertRaisesRegex(ContractError, "identities differ"):
            validate_dataset(d)

    def test_missing_model_parameter_is_rejected_not_filled(self):
        root = self.fixture()
        p = root / "candidate_000/result.json"
        d = self.read(p)
        del d["parameters"]["W"]
        self.write(p, d)
        with self.assertRaisesRegex(ContractError, "parameters"):
            self.load(root)

    def test_saved_ac_bias_contradiction_is_rejected(self):
        root = self.fixture()
        p = root / "candidate_000/result.json"
        d = self.read(p)
        d["ac_bias_comparison"] = {"VG_V": {"baseline": 2., "candidate": 3., "unchanged": True}}
        self.write(p, d)
        with self.assertRaisesRegex(ContractError, "bias comparison flag"):
            self.load(root)

    def test_processed_measurements_cannot_hide_a_failed_execution(self):
        root = self.fixture()
        detail = self.read(root / "candidate_000/result.json")
        stage = detail["analyses"]["ac"]
        stage["return_code"] = 1
        self.update_row(root, "candidate_000", analyses=detail["analyses"])
        ledger = self.read(root / "launch_ledger.json")
        ledger["attempts"][1].update(return_code=1, state="failed")
        self.write(root / "launch_ledger.json", ledger)
        self.write(root / "candidate_000/ac/execution.json", {"process_started": True, "return_code": 1, "failure": "Synthetic failure"})
        with self.assertRaisesRegex(ContractError, "measurement.*execution|execution.*measurement"):
            self.load(root)

    def test_prestart_failure_and_unknown_start_remain_distinct_without_measurements(self):
        for i, started in enumerate((False, None)):
            with self.subTest(started=started):
                root = self.fixture(outcomes=("budget",), completed=False, name=f"failure_{i}")
                detail = self.read(root / "candidate_000/result.json")
                analyses = detail["analyses"]
                analyses["dc"].update(executed=started, attempt_id=1, failure="Synthetic startup failure",
                                      files={"execution.json": "candidate_000/op/execution.json"})
                changed = dict(detail["summary"], status="simulation_failed", analyses=analyses)
                changed.update(feasibility(changed))
                self.update_row(root, "candidate_000", **changed)
                summary = self.read(root / "summary.json")
                summary["counts"] = {"simulation_failed": 1}
                self.write(root / "summary.json", summary)
                self.write(root / "candidate_000/op/execution.json", {"process_started": started, "return_code": None, "failure": "Synthetic startup failure"})
                self.write(root / "launch_ledger.json", {"totals": {"reserved_attempts": 1}, "attempts": [{
                    "attempt_id": 1, "point_id": "candidate_000", "analysis": "dc", "scope": "candidate",
                    "state": "failed", "process_started": started, "return_code": None,
                    "execution_path": "candidate_000/op/execution.json"}]})
                r = self.load(root)["records"][0]
                self.assertIs(r["analyses"]["dc"]["process_started"], started)
                self.assertEqual(r["analyses"]["dc"]["completion_state"], "failed")
                self.assertIsNone(r["measurements"]["VG_V"]["value"])
                self.assertFalse(r["optimisation"]["feasibility"])

    def _r02_without_ledger(self):
        root = self.fixture()
        (root / "launch_ledger.json").unlink()
        return root

    def test_r02_a_unstarted_execution_cannot_hide_behind_missing_ledger(self):
        root = self._r02_without_ledger()
        self.write(root / "candidate_000/ac/execution.json", {"process_started": False, "return_code": 0, "failure": None})
        with self.assertRaisesRegex(ContractError, "start|execution|measurement"):
            self.load(root)

    def test_r02_b_stage_nonzero_exit_survives_missing_execution_and_ledger(self):
        root = self._r02_without_ledger()
        (root / "candidate_000/ac/execution.json").unlink()
        detail = self.read(root / "candidate_000/result.json")
        detail["analyses"]["ac"]["return_code"] = 1
        self.update_row(root, "candidate_000", analyses=detail["analyses"])
        with self.assertRaisesRegex(ContractError, "execution|measurement|exit"):
            self.load(root)

    def test_r02_stage_failure_and_failed_state_cannot_be_ignored(self):
        for index, change in enumerate(({"failure": "Synthetic explicit failure"}, {"state": "failed"})):
            root = self.fixture(name=f"stage_failure_{index}")
            (root / "launch_ledger.json").unlink()
            (root / "candidate_000/ac/execution.json").unlink()
            detail = self.read(root / "candidate_000/result.json")
            detail["analyses"]["ac"].update(change)
            self.update_row(root, "candidate_000", analyses=detail["analyses"])
            with self.subTest(change=change), self.assertRaisesRegex(ContractError, "failure|failed|measurement"):
                self.load(root)

    def test_r02_ledger_explicit_failure_cannot_hide_in_completed_state(self):
        root = self.fixture()
        ledger = self.read(root / "launch_ledger.json")
        ledger["attempts"][1]["failure"] = "Synthetic explicit ledger failure"
        self.write(root / "launch_ledger.json", ledger)
        with self.assertRaisesRegex(ContractError, "failure|failed|measurement"):
            self.load(root)

    def test_r02_optional_missing_evidence_does_not_erase_valid_measurements(self):
        root = self._r02_without_ledger()
        (root / "candidate_000/ac/execution.json").unlink()
        record = self.load(root)["records"][0]
        self.assertEqual(record["measurements"]["gain_magnitude_V_per_V"]["value"], 2)
        self.assertTrue(record["optimisation"]["feasibility"])
        self.assertIsNone(record["analyses"]["ac"]["process_started"])

    def test_r02_unknown_execution_start_is_not_promoted_to_success(self):
        root = self._r02_without_ledger()
        self.write(root / "candidate_000/ac/execution.json", {"process_started": None, "return_code": 0, "failure": None})
        record = self.load(root)["records"][0]
        self.assertIsNone(record["analyses"]["ac"]["process_started"])
        self.assertTrue(record["analyses"]["ac"]["source_executed"])

    def test_r02_all_three_consistent_sources_remain_valid(self):
        record = self.load(self.fixture())["records"][0]
        self.assertTrue(record["optimisation"]["feasibility"])
        self.assertTrue(record["analyses"]["ac"]["process_started"])

    def test_r02_present_phase2a_ledger_cannot_be_silently_ignored(self):
        root = self.fixture("phase2a", ("valid", "triode"))
        self.write(root / "launch_ledger.json", {"attempts": [{"point_id": "rd_000", "analysis": "dc",
                   "scope": "candidate", "process_started": False, "return_code": 1, "state": "failed"}]})
        with self.assertRaisesRegex(ContractError, "Ledger|execution|start"):
            self.load(root)

    def test_r03_matching_ledger_id_is_preserved_and_verified(self):
        record = self.load(self.fixture())["records"][0]
        for name, expected in (("dc", 1), ("ac", 2)):
            analysis = record["analyses"][name]
            self.assertEqual(analysis["attempt_id"], expected)
            self.assertEqual(analysis.get("attempt_id_source"), "ledger")
            self.assertIs(analysis.get("attempt_id_ledger_verified"), True)

    def test_r03_conflicting_ledger_id_is_still_rejected(self):
        root = self.fixture()
        detail = self.read(root / "candidate_000/result.json")
        detail["analyses"]["ac"]["attempt_id"] = 99
        self.update_row(root, "candidate_000", analyses=detail["analyses"])
        with self.assertRaisesRegex(ContractError, "attempt identity"):
            self.load(root)

    def test_r03_stage_id_survives_missing_ledger_with_unverified_provenance(self):
        record = self.load(self._r02_without_ledger())["records"][0]
        for name, expected in (("dc", 1), ("ac", 2)):
            analysis = record["analyses"][name]
            self.assertEqual(analysis["attempt_id"], expected)
            self.assertEqual(analysis.get("attempt_id_source"), "stage")
            self.assertIs(analysis.get("attempt_id_ledger_verified"), False)

    def test_r03_legacy_missing_id_is_not_invented(self):
        root = self._r02_without_ledger()
        detail = self.read(root / "candidate_000/result.json")
        for stage in detail["analyses"].values():
            del stage["attempt_id"]
        self.update_row(root, "candidate_000", analyses=detail["analyses"])
        record = self.load(root)["records"][0]
        self.assertIsNone(record["analyses"]["dc"]["attempt_id"])
        self.assertEqual(record["analyses"]["dc"].get("attempt_id_source"), "not_recorded")
        self.assertIsNone(record["analyses"]["dc"].get("attempt_id_ledger_verified"))

    def test_r03_stage_id_does_not_confirm_an_unknown_process_start(self):
        root = self._r02_without_ledger()
        self.write(root / "candidate_000/ac/execution.json", {"process_started": None, "return_code": 0})
        analysis = self.load(root)["records"][0]["analyses"]["ac"]
        self.assertEqual(analysis["attempt_id"], 2)
        self.assertIsNone(analysis["process_started"])


if __name__ == "__main__":
    unittest.main()

"""Offline Circuit View contracts. All generated records are synthetic, never LTspice evidence."""

import copy
import contextlib
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_circuit_view as view


class CircuitViewTests(unittest.TestCase):
    def setUp(self):
        original = view.ROOT
        (original / ".tmp").mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="circuit_view_", dir=original / ".tmp")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in ("circuits/common_source_op.cir", "ui/circuit_view.template.html", "ui/app.js", "ui/styles.css"):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original / name, target)
        self.addCleanup(patch.stopall)
        patch.object(view, "ROOT", self.root).start()
        patch("subprocess.Popen", side_effect=AssertionError("No processes in offline Circuit View tests")).start()

    def test_default_without_historical_outputs_uses_canonical_source(self):
        self.assertFalse((self.root / "outputs").exists())
        target, data = view.build()
        self.assertTrue(target.is_file())
        circuit = data["point"]["circuit"]
        self.assertEqual((circuit["VDD_V"], circuit["RD_ohm"], circuit["VBIAS_V"]), (5, 2000, 2))
        self.assertEqual(circuit["capacitances_F"], dict.fromkeys(("cgs", "cgd", "cdb"), 0))
        self.assertEqual(next(p["nodes"] for p in circuit["components"] if p["name"] == "M1"), ["d", "g", "s", "s"])
        self.assertEqual(next(p["nodes"] for p in circuit["components"] if p["name"] == "VSOURCE"), ["s", "0"])
        self.assertEqual(circuit["VSOURCE_V"], 0)
        self.assertEqual(len(circuit["components"]), 5)
        self.assertEqual(data["status"], "not_simulated")

    def test_default_preserves_unknown_current_region_and_excitation(self):
        target, data = view.build()
        for key in view.MEASUREMENTS:
            self.assertIsNone(data["point"][key])
        self.assertIsNone(data["region"])
        self.assertIsNone(data["point"]["gate_ac_V"])
        self.assertIsNone(data["optimization_feasible"])
        self.assertFalse(any(data["observation"]["mask"].values()))
        html = target.read_text(encoding="utf-8")
        embedded = json.loads(re.search(r'<script id="workbenchData"[^>]*>(.*?)</script>', html, re.S)[1])
        self.assertIsNone(embedded["point"]["ID_A"])
        self.assertIn('finite(row.ID_A)?row.ID_A*1000:null', html)

    def test_default_tracks_changed_input_instead_of_hardcoded_baseline(self):
        path = self.root / "circuits/common_source_op.cir"
        path.write_text(path.read_text().replace("RD=2000", "RD=2200"), encoding="utf-8")
        self.assertEqual(view.default_data()["point"]["circuit"]["RD_ohm"], 2200)

    def test_default_rejects_changed_body_connection(self):
        path = self.root / "circuits/common_source_op.cir"
        path.write_text(path.read_text().replace("M1 d g s s", "M1 d g s 0"), encoding="utf-8")
        with self.assertRaises(ValueError):
            view.default_data()

    def test_default_ac_label_is_taken_from_actual_source(self):
        path = self.root / "circuits/common_source_op.cir"
        source = path.read_text()
        for gate in ("VGATE g 0 DC {VBIAS} AC 1", "  vgate g 0 DC {VBIAS} AC 1 ; configured excitation"):
            with self.subTest(gate=gate):
                path.write_text(source.replace("VGATE g 0 DC {VBIAS}", gate), encoding="utf-8")
                self.assertEqual(view.default_data()["point"]["gate_ac_V"], 1)
                self.assertIsNone(view.default_data()["point"]["gain_magnitude_V_per_V"])

    def write(self, path, value):
        path.write_text(json.dumps(value), encoding="utf-8")

    def fixture(self, outcome="valid", name="synthetic_random"):
        """Explicitly synthetic records; source consistency is tested, not circuit physics."""
        exp = self.root / "outputs" / name
        point = exp / "candidate_001"
        point.mkdir(parents=True)
        source = (self.root / "circuits/common_source_op.cir").read_text()
        circuit = view.parse_circuit(source)
        caps = dict.fromkeys(("cgs", "cgd", "cdb"), 1e-12)
        manifest = {"schema": "analogopt.part3b.v1", "method": "uniform_random_continuous", "seed": 0,
                    "evidence_kind": "synthetic_fixture", "capacitances_F": caps,
                    "source_sha256": {"circuits/common_source_op.cir": hashlib.sha256((self.root / "circuits/common_source_op.cir").read_bytes()).hexdigest()}}
        candidate = {"id": "candidate_001", "RD_ohm": 2000, "VBIAS_V": 2}
        row = {**candidate, **dict.fromkeys(view.MEASUREMENTS), "result_directory": "candidate_001",
               "status": "valid", "region": "saturation", "reason": "", "dc_validated": True,
               "ac_validated": True, "diagnostic_only": False, "optimization_feasible": outcome == "valid",
               "bandwidth_status": "found"}
        if outcome == "unexecuted":
            row.update(status="budget_exhausted", region=None, reason="Part 3B launch budget exhausted",
                       dc_validated=False, ac_validated=False, bandwidth_status="not_measured")
        else:
            vd = .5 if outcome == "triode" else 4
            row.update(VG_V=2, VD_V=vd, VS_V=0, ID_A=.0005, VGS_V=2, VDS_V=vd,
                       saturation_margin_V=vd-1, power_W=.0025)
            if outcome == "triode":
                row.update(status="invalid_region", region="triode", dc_validated=False, ac_validated=False,
                           reason="DC rejected: triode; DC check failed: level1_saturation_current; DC check failed: saturation", bandwidth_status="not_measured_dc_rejected")
            else:
                row.update(gain_real_V_per_V=-2, gain_imag_V_per_V=0, gain_magnitude_V_per_V=2,
                           gain_dB=6.020599913279624, gain_phase_deg=180, reference_frequency_Hz=1,
                           bandwidth_Hz=1e6 if outcome == "valid" else None,
                           bandwidth_status="found" if outcome == "valid" else "not_found_within_sweep")
        analyses, attempts = {}, []
        for kind, folder in (("dc", "op"), ("ac", "ac")):
            executed = outcome != "unexecuted" and (kind == "dc" or outcome != "triode")
            stage = {"attempted": kind == "dc" or executed, "executed": executed,
                     "return_code": 0 if executed else None, "files": {},
                     "measurement_status": "rejected" if kind == "dc" and outcome == "triode" else "valid" if executed else "not_run"}
            if executed:
                (point / folder).mkdir()
                netlist = view.build_variant(source, caps, (80, 1, 1e10) if kind == "ac" else None)
                (point / folder / "circuit.cir").write_text(netlist, encoding="utf-8")
                for name in ("circuit.raw", "circuit.log", "execution.json"):
                    (point / folder / name).write_text("SYNTHETIC FIXTURE, not LTspice output", encoding="utf-8")
                stage["files"] = {name: f"candidate_001/{folder}/{name}" for name in ("circuit.cir", "circuit.raw", "circuit.log", "execution.json")}
                attempts.append({"point_id": "candidate_001", "analysis": kind, "process_started": True, "return_code": 0})
            analyses[kind] = stage
        row["analyses"] = analyses
        detail = {"parameters": circuit["parameters"], "capacitances_F": caps, "analyses": analyses, "summary": row}
        if outcome != "unexecuted":
            detail["dc"] = {"measurements": {k: row[k] for k in ("VG_V", "VD_V", "VS_V", "ID_A", "VGS_V", "VDS_V")},
                            "region": {"classification": row["region"], "threshold_V": 1, "overdrive_V": 1}}
            detail["power"] = {"supply_power_delivered_W": row["power_W"]}
        if outcome not in ("unexecuted", "triode"):
            detail["ac"] = {"reference": {"valid": True, "magnitude_V_per_V": 2, "magnitude_dB": row["gain_dB"],
                                          "phase_deg": 180, "frequency_Hz": 1},
                            "cutoff": {"upper_3dB_Hz": row["bandwidth_Hz"], "status": row["bandwidth_status"]},
                            "samples": [{"gain_real": -2, "gain_imag": 0}]}
        record = {"candidate": candidate, "row": row, "observation": {
            "values": {k: row[k] for k in view.OBJECTIVES}, "mask": {k: view.finite(row[k]) for k in view.OBJECTIVES}}}
        self.write(exp / "manifest.json", manifest)
        self.write(exp / "evaluations.json", {"schema": manifest["schema"], "records": [record]})
        self.write(exp / "launch_ledger.json", {"attempts": attempts})
        self.write(exp / "metrics_input.json", {"pareto_ids": [candidate["id"]] if outcome == "valid" else []})
        self.write(point / "result.json", detail)
        return exp, point, record, detail

    def export(self, exp):
        return view.build(self.root / "outputs" / "view", exp, "candidate_001")

    def save_record(self, exp, point, record, detail):
        detail["summary"] = copy.deepcopy(record["row"])
        self.write(point / "result.json", detail)
        self.write(exp / "evaluations.json", {"schema": "analogopt.part3b.v1", "records": [record]})

    def test_complete_saved_candidate_preserves_complex_gain_masks_and_evidence(self):
        exp, _, _, _ = self.fixture()
        _, data = self.export(exp)
        self.assertEqual(data["point"]["gain_real_V_per_V"], -2)
        self.assertEqual(data["point"]["gain_magnitude_V_per_V"], 2)
        self.assertEqual(data["point"]["gate_ac_V"], 1)
        self.assertTrue(data["pareto_member"])
        self.assertTrue(data["optimization_feasible"])
        self.assertTrue(all(data["observation"]["mask"].values()))
        self.assertIn("SYNTHETIC FIXTURE", data["source_status"])
        self.assertEqual(next(p["nodes"] for p in data["point"]["circuit"]["components"] if p["name"] == "C_cdb"), ["d", "s"])
        self.assertTrue(any(item["label"] == "ac/circuit.raw" for item in data["evidence"]))

    def test_dc_rejected_candidate_keeps_power_and_skips_ac(self):
        exp, _, _, _ = self.fixture("triode")
        _, data = self.export(exp)
        self.assertEqual(data["status"], "invalid_region")
        self.assertEqual(data["region"], "triode")
        self.assertEqual(data["point"]["power_W"], .0025)
        self.assertIsNone(data["point"]["gain_real_V_per_V"])
        self.assertIsNone(data["point"]["gate_ac_V"])
        self.assertFalse(data["analyses"]["ac"]["executed"])
        self.assertEqual(data["observation"]["mask"], dict(zip(view.OBJECTIVES, (False, False, True))))
        self.assertEqual(data["reason"], "DC rejected: triode; DC check failed: level1_saturation_current; DC check failed: saturation")
        self.assertFalse(any(e["label"].startswith("ac/") for e in data["evidence"]))

    def test_unexecuted_candidate_is_reconstructed_without_inferred_region(self):
        exp, _, _, _ = self.fixture("unexecuted")
        _, data = self.export(exp)
        self.assertIn("Reconstructed design", data["source_status"])
        self.assertEqual(data["status"], "budget_exhausted")
        self.assertTrue(data["analyses"]["dc"]["attempted"])
        self.assertFalse(data["analyses"]["dc"]["executed"])
        self.assertIsNone(data["region"])
        self.assertTrue(all(data["point"][k] is None for k in view.MEASUREMENTS))
        self.assertFalse(any(data["observation"]["mask"].values()))

    def test_missing_bandwidth_stays_null_and_is_not_optimisation_feasible(self):
        exp, _, _, _ = self.fixture("missing_bandwidth")
        _, data = self.export(exp)
        self.assertIsNone(data["point"]["bandwidth_Hz"])
        self.assertEqual(data["bandwidth_status"], "not_found_within_sweep")
        self.assertEqual(data["point"]["gain_magnitude_V_per_V"], 2)
        self.assertFalse(data["optimization_feasible"])
        self.assertFalse(data["observation"]["mask"]["bandwidth_Hz"])

    def test_missing_optional_ledger_metrics_and_raw_are_explicit(self):
        exp, point, _, _ = self.fixture()
        for path in (exp / "launch_ledger.json", exp / "metrics_input.json", point / "op/circuit.raw"):
            path.unlink()  # Only this test's synthetic fixture.
        _, data = self.export(exp)
        self.assertIsNone(data["pareto_member"])
        self.assertEqual(data["analyses"]["dc"]["ledger_status"], "unavailable")
        self.assertIn("op/circuit.raw", data["missing_evidence"])
        self.assertFalse(any(e["label"] == "op/circuit.raw" for e in data["evidence"]))

    def test_identity_summary_and_parameter_contradictions_fail_closed(self):
        exp, point, record, detail = self.fixture()
        record["candidate"]["RD_ohm"] = 2200
        self.save_record(exp, point, record, detail)
        with self.assertRaises(ValueError):
            self.export(exp)

    def test_summary_disagreement_fails_closed(self):
        exp, point, record, detail = self.fixture()
        detail["summary"] = {**record["row"], "power_W": 99}
        self.write(point / "result.json", detail)
        with self.assertRaises(ValueError):
            self.export(exp)

    def test_masks_cannot_hide_or_invent_objectives(self):
        exp, point, record, detail = self.fixture()
        record["observation"]["mask"]["power_W"] = False
        self.save_record(exp, point, record, detail)
        with self.assertRaises(ValueError):
            self.export(exp)

    def test_netlist_and_capacitance_contradictions_fail_closed(self):
        exp, point, _, _ = self.fixture()
        path = point / "op/circuit.cir"
        path.write_text(path.read_text().replace("RD=2000", "RD=2200"), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.export(exp)

    def test_reconstruction_requires_source_hash_and_historical_fixed_inputs(self):
        exp, _, _, _ = self.fixture("unexecuted")
        manifest = json.loads((exp / "manifest.json").read_text())
        manifest["source_sha256"] = {}
        self.write(exp / "manifest.json", manifest)
        with self.assertRaises(ValueError):
            self.export(exp)

    def test_plan_and_duplicate_candidate_records_are_rejected(self):
        exp, _, record, _ = self.fixture()
        self.write(exp / "evaluations.json", {"schema": "analogopt.part3b.v1", "records": [record, record]})
        with self.assertRaises(ValueError):
            self.export(exp)
        self.write(exp / "manifest.json", {"schema": "analogopt.part3b.plan.v1", "status": "plan_only_not_simulated"})
        with self.assertRaises(ValueError):
            self.export(exp)

    def test_missing_malformed_and_nonfinite_json_fail_closed(self):
        exp, point, _, detail = self.fixture()
        path = point / "result.json"
        for text in ("[]", "{", json.dumps({**detail, "untrusted": float('nan')}), '{"x":1e999}'):
            with self.subTest(text=text[:20]):
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.export(exp)
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            self.export(exp)

    def test_candidate_input_output_and_evidence_paths_cannot_escape(self):
        exp, point, record, detail = self.fixture()
        for candidate in ("../candidate_001", "candidate_001/../manifest.json"):
            with self.assertRaises(ValueError):
                view.build(self.root / "outputs" / "view", exp, candidate)
        with self.assertRaises(ValueError):
            view.build(self.root.parent / "outside_view")
        with self.assertRaises(ValueError):
            view.candidate_data(self.root.parent, "candidate_001", self.root / "outputs/view")
        record["row"]["analyses"]["dc"]["files"]["circuit.raw"] = "../../private.raw"
        self.save_record(exp, point, record, detail)
        with self.assertRaises(ValueError):
            self.export(exp)

    def test_html_does_not_embed_private_paths_commands_or_untrusted_markup(self):
        exp, point, record, detail = self.fixture()
        secret = r'E:\private\developer\token.txt'
        attack = '</script><script>globalThis.injected=true</script>__APP__'
        manifest = json.loads((exp / "manifest.json").read_text())
        manifest.update(python_executable=secret, command=[secret], arbitrary=attack)
        self.write(exp / "manifest.json", manifest)
        record["row"].update(reason=attack, exception_notes=[secret], unrelated_private=secret)
        self.save_record(exp, point, record, detail)
        target, _ = self.export(exp)
        html = target.read_text(encoding="utf-8")
        encoded = re.search(r'<script id="workbenchData"[^>]*>(.*?)</script>', html, re.S)[1]
        self.assertNotIn('<', encoded)
        self.assertNotIn(secret, html)
        self.assertNotIn(attack, html)
        self.assertIn('free-form details withheld', html)
        self.assertNotRegex(html, r'<script[^>]+src=|<link[^>]+href="https?://')

    def test_existing_output_and_input_experiment_are_never_overwritten(self):
        exp, _, _, _ = self.fixture()
        target, _ = self.export(exp)
        before = target.read_bytes()
        with self.assertRaises(ValueError):
            self.export(exp)
        self.assertEqual(target.read_bytes(), before)
        with self.assertRaises(ValueError):
            view.build(exp / "new_view", exp, "candidate_001")

    def test_recorded_pareto_membership_is_not_recomputed(self):
        exp, _, _, _ = self.fixture()
        self.write(exp / "metrics_input.json", {"pareto_ids": []})
        _, data = self.export(exp)
        self.assertTrue(data["optimization_feasible"])
        self.assertFalse(data["pareto_member"])

    def test_ledger_cannot_turn_unexecuted_candidate_into_confirmed_launch(self):
        exp, _, _, _ = self.fixture("unexecuted")
        self.write(exp / "launch_ledger.json", {"attempts": [{"point_id": "candidate_001", "analysis": "dc", "process_started": True, "return_code": 0}]})
        with self.assertRaises(ValueError):
            self.export(exp)

    def test_contradictory_saved_complex_gain_is_rejected(self):
        exp, point, record, detail = self.fixture()
        detail["ac"]["samples"][0]["gain_real"] = 99
        self.save_record(exp, point, record, detail)
        with self.assertRaises(ValueError):
            self.export(exp)

    def test_historical_fixed_parameters_are_not_filled_from_current_defaults(self):
        exp, point, record, detail = self.fixture("unexecuted")
        detail["parameters"]["KP"] = .002
        self.save_record(exp, point, record, detail)
        with self.assertRaises(ValueError):
            self.export(exp)

    def test_json_script_escaping_does_not_depend_on_metadata_filtering(self):
        data = view.default_data()
        data["reason"] = '</script><script>globalThis.injected=true</script>'
        with patch.object(view, "default_data", return_value=data):
            target, _ = view.build()
        html = target.read_text(encoding="utf-8")
        encoded = re.search(r'<script id="workbenchData"[^>]*>(.*?)</script>', html, re.S)[1]
        self.assertNotIn('<', encoded)
        self.assertEqual(json.loads(encoded)["reason"], data["reason"])

    def test_ledger_bool_and_integer_are_not_interchangeable(self):
        exp, _, _, _ = self.fixture()
        path = exp / "launch_ledger.json"
        original = json.loads(path.read_text())
        for key, value in (("process_started", 1), ("return_code", False)):
            with self.subTest(key=key):
                ledger = copy.deepcopy(original)
                ledger["attempts"][0][key] = value
                self.write(path, ledger)
                with self.assertRaises(ValueError):
                    self.export(exp)

    def cv01_missing_bandwidth(self):
        exp, point, record, detail = self.fixture()
        record["row"].update(bandwidth_Hz=None, bandwidth_status="not_found_within_sweep")
        record["observation"]["values"]["bandwidth_Hz"] = None
        record["observation"]["mask"]["bandwidth_Hz"] = False
        detail["ac"]["cutoff"].update(upper_3dB_Hz=None, status="not_found_within_sweep")
        self.save_record(exp, point, record, detail)
        return exp, point, record, detail

    def assert_cv01_rejected(self, exp, point, output=None):
        output = output or self.root / "outputs/view"
        paths = (exp / "evaluations.json", point / "result.json")
        original = [p.read_bytes() for p in paths]
        with self.assertRaisesRegex(ValueError, "CV-01") as caught:
            view.build(output, exp, "candidate_001")
        self.assertFalse(output.exists())
        self.assertEqual([p.read_bytes() for p in paths], original)
        return str(caught.exception)

    def test_cv01_feasible_missing_bandwidth_is_rejected(self):
        exp, point, _, _ = self.cv01_missing_bandwidth()
        diagnostic = self.assert_cv01_rejected(exp, point)
        self.assertIn("bandwidth_Hz", diagnostic)

    def test_cv01_feasible_without_found_bandwidth_status_is_rejected(self):
        for status in ("not_found_within_sweep", "reference_unavailable", "not_measured"):
            with self.subTest(status=status):
                exp, point, record, detail = self.fixture(name=status)
                record["row"]["bandwidth_status"] = status
                detail["ac"]["cutoff"]["status"] = status
                self.save_record(exp, point, record, detail)
                self.assert_cv01_rejected(exp, point, self.root / "outputs" / ("view_" + status))

    def test_cv01_feasible_nonpositive_objectives_are_rejected(self):
        for key in view.OBJECTIVES:
            for value in (0, -1):
                with self.subTest(objective=key, value=value):
                    name = key + str(value)
                    exp, point, record, detail = self.fixture(name=name)
                    record["row"][key] = value
                    record["observation"]["values"][key] = value
                    # Zero/negative finite values remain available; availability is not feasibility.
                    if key == "bandwidth_Hz":
                        detail["ac"]["cutoff"]["upper_3dB_Hz"] = value
                    elif key == "power_W":
                        detail["power"]["supply_power_delivered_W"] = value
                    else:
                        detail["ac"]["reference"]["magnitude_V_per_V"] = value
                    self.save_record(exp, point, record, detail)
                    self.assert_cv01_rejected(exp, point, self.root / "outputs" / ("view_" + name))

    def test_cv01_feasible_rejected_region_is_rejected(self):
        exp, point, record, detail = self.fixture()
        record["row"]["region"] = "triode"
        detail["dc"]["region"]["classification"] = "triode"
        self.save_record(exp, point, record, detail)
        self.assert_cv01_rejected(exp, point)

    def test_cv01_false_feasibility_with_complete_valid_objectives_is_rejected(self):
        exp, point, record, detail = self.fixture()
        record["row"]["optimization_feasible"] = False
        self.write(exp / "metrics_input.json", {"pareto_ids": []})
        self.save_record(exp, point, record, detail)
        self.assert_cv01_rejected(exp, point)

    def test_cv01_optional_objectives_must_match_when_recorded(self):
        for index, objectives in enumerate((None, {"bandwidth_Hz": 1e6},
                                            {"gain_magnitude_V_per_V": 2, "bandwidth_Hz": 2e6, "power_W": .0025})):
            with self.subTest(objectives=objectives):
                exp, point, record, detail = self.fixture(name="objectives_" + str(index))
                record["row"]["objectives"] = objectives
                self.save_record(exp, point, record, detail)
                self.assert_cv01_rejected(exp, point, self.root / "outputs" / ("view_" + str(index)))

    def test_cv01_matching_objectives_export_without_rewriting_records(self):
        exp, point, record, detail = self.fixture()
        record["row"]["objectives"] = {k: record["row"][k] for k in view.OBJECTIVES}
        self.save_record(exp, point, record, detail)
        paths = (exp / "evaluations.json", point / "result.json")
        original = [p.read_bytes() for p in paths]
        with patch("optimization.pareto_front", side_effect=AssertionError("View must not recompute Pareto")):
            _, data = self.export(exp)
        self.assertTrue(data["optimization_feasible"])
        self.assertTrue(all(data["observation"]["mask"].values()))
        self.assertEqual([p.read_bytes() for p in paths], original)

    def test_cv01_mask_cannot_invent_missing_bandwidth(self):
        exp, point, record, detail = self.cv01_missing_bandwidth()
        record["observation"]["mask"]["bandwidth_Hz"] = True
        self.save_record(exp, point, record, detail)
        self.assert_cv01_rejected(exp, point)

    def test_cv01_cli_explains_rejection_without_exporting(self):
        exp, point, _, _ = self.cv01_missing_bandwidth()
        paths = (exp / "evaluations.json", point / "result.json")
        original = [p.read_bytes() for p in paths]
        output = self.root / "outputs/view"
        with contextlib.redirect_stdout(io.StringIO()) as text:
            code = view.main(["--experiment", str(exp), "--candidate", "candidate_001", "--output", str(output)])
        self.assertEqual(code, 1)
        self.assertIn("CV-01", text.getvalue())
        self.assertIn("bandwidth_Hz", text.getvalue())
        self.assertNotIn("Traceback", text.getvalue())
        self.assertFalse(output.exists())
        self.assertEqual([p.read_bytes() for p in paths], original)

    def test_cv01_feasible_invalid_ac_reference_is_rejected(self):
        exp, point, record, detail = self.fixture()
        detail["ac"]["reference"]["valid"] = False
        self.save_record(exp, point, record, detail)
        self.assert_cv01_rejected(exp, point)


if __name__ == "__main__":
    unittest.main()

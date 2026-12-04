"""Engineering interpretation checks using explicit synthetic inputs, not simulation evidence."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from engineering_trace import engineering_quantities, parse_circuit, rejection_explanation
from run_common_source_ac import build_variant


class EngineeringTraceTests(unittest.TestCase):
    def setUp(self):
        self.source = (Path(__file__).resolve().parents[1] / "circuits/common_source_op.cir").read_text()
        self.circuit = parse_circuit(self.source)

    def test_supported_topology_and_optional_capacitor_connections(self):
        self.assertEqual(len(self.circuit["components"]), 5)
        caps = {"cgs": 1e-12, "cgd": 2e-12, "cdb": 3e-12}
        candidate = parse_circuit(build_variant(self.source, caps))
        self.assertEqual(candidate["capacitances_F"], caps)
        self.assertEqual(len(candidate["components"]), 8)
        self.assertEqual(candidate, parse_circuit(build_variant(self.source, caps, (80, 1, 1e10))))
        self.assertEqual(candidate["model"], {"LEVEL": 1, "VTO": 1, "KP": .001, "LAMBDA": .02, "GAMMA": 0})

    def test_unsupported_changes_reject_stale_circuit_view(self):
        for before, after in (("RD supply d", "RD supply s"),
                              ("M1 d g s s", "M1 d g s 0"),
                              ("GAMMA=0", "GAMMA=1"),
                              (".temp 27", ".temp 50"),
                              ("W={W}", "W=20e-6"),
                              (".op", ".include extra.lib\n.op"),
                              (".op", "Rextra d 0 1000\n.op")):
            with self.subTest(after=after), self.assertRaises(ValueError):
                parse_circuit(self.source.replace(before, after))
        with self.assertRaisesRegex(ValueError, "Capacitor topology"):
            parse_circuit(build_variant(self.source, {"cgs": 1e-12, "cgd": 0, "cdb": 0}).replace("C_cgs g s", "C_cgs g 0"))

    def test_threshold_margin_and_region_with_boundary_cases(self):
        for vg, vd, region in ((.8, 5, "cutoff"), (1, 5, "cutoff"),
                               (2, .5, "triode"), (2, 1, "saturation"),
                               (2, 4, "saturation"), (2, -.1, "unsupported_reverse_bias")):
            with self.subTest(vg=vg, vd=vd):
                values = {"v(g)": vg, "v(d)": vd, "v(s)": 0, "id(m1)": .0005,
                          "v(supply)": 5, "i(vdd)": -.0005}
                e = engineering_quantities(values, self.circuit)
                self.assertEqual(e["region"], region)
                self.assertEqual(e["MOSFET"]["VT_V"], 1)
                self.assertAlmostEqual(e["MOSFET"]["VOV_V"], vg-1)
                self.assertAlmostEqual(e["saturation_margin_V"], vd-(vg-1))
                self.assertAlmostEqual(e["power_W"], .0025)
                self.assertIn("not a measured threshold", e["threshold_source"])

    def rejection_fixture(self, vg=2, vd=.9):
        e = engineering_quantities({"v(g)": vg, "v(d)": vd, "v(s)": 0, "id(m1)": .0005,
                                   "v(supply)": 5, "i(vdd)": -.0005}, self.circuit)
        row = {"RD_ohm": 8000, "VBIAS_V": vg, "region": e["region"], "status": "invalid_region"}
        return row, e

    def test_rejection_explains_triode_and_cutoff_with_actual_inequalities(self):
        for vg, vd, region, checks in ((2, .9, "triode", [True, False]),
                                        (.8, 5, "cutoff", [False, True]),
                                        (1, 5, "cutoff", [False, True])):
            with self.subTest(vg=vg):
                row, e = self.rejection_fixture(vg, vd)
                explanation = rejection_explanation(row, e, self.circuit)
                self.assertTrue(explanation["confirmed"])
                self.assertEqual(explanation["region"], region)
                self.assertEqual([c["passed"] for c in explanation["criteria"]], checks)
                self.assertEqual(explanation["values"]["VD_V"], vd)

    def test_missing_or_non_finite_evidence_is_unknown_not_zero(self):
        for value in (None, float("nan"), float("inf")):
            row, e = self.rejection_fixture()
            e["MOSFET"]["VT_V"] = value
            explanation = rejection_explanation(row, e, self.circuit)
            self.assertFalse(explanation["confirmed"])
            self.assertIsNone(explanation["region"])
            self.assertIsNone(explanation["values"]["VT_V"])
            self.assertIn("VT_V", explanation["missing_fields"])
        self.assertFalse(rejection_explanation({}, None, None)["confirmed"])

    def test_contradictory_region_or_voltage_difference_is_unknown(self):
        for field, value in (("VGS_V", 3), ("VDS_V", 2), ("VOV_V", .5)):
            row, e = self.rejection_fixture()
            e["MOSFET"][field] = value
            explanation = rejection_explanation(row, e, self.circuit)
            self.assertFalse(explanation["confirmed"])
            self.assertEqual(explanation["evidence_status"], "inconsistent_data")
        row, e = self.rejection_fixture()
        row["region"] = "cutoff"
        self.assertFalse(rejection_explanation(row, e, self.circuit)["confirmed"])

    def test_unsupported_model_and_other_failures_do_not_invent_region_cause(self):
        row, e = self.rejection_fixture()
        self.assertEqual(rejection_explanation(row, e, {})["evidence_status"], "unsupported_model")
        row["status"] = "measurement_failed"
        self.assertEqual(rejection_explanation(row, e, self.circuit)["evidence_status"], "other_failure")


if __name__ == "__main__":
    unittest.main()

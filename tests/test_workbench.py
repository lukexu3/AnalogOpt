"""Viewer export checks; fixture values are synthetic and never presented as simulation evidence."""

import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_workbench import ROOT, build, load_case, workspace_path
from engineering_trace import parse_circuit
from run_common_source_ac import build_variant


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="public_synthetic_")
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        from unittest.mock import patch
        import shutil
        guard = patch("build_workbench.ROOT", self.directory)
        guard.start(); self.addCleanup(guard.stop)
        (self.directory/"ui").mkdir()
        for resource in ("workbench.template.html", "styles.css", "app.js"):
            shutil.copyfile(ROOT/"ui"/resource, self.directory/"ui"/resource)
        self.point = self.directory / "point"
        (self.point / "ac").mkdir(parents=True)
        (self.point / "op").mkdir()
        for relative in ("ac/circuit.raw", "ac/circuit.log"):
            (self.point / relative).write_text("synthetic fixture", encoding="utf-8")
        source = (ROOT / "circuits/common_source_op.cir").read_text(encoding="utf-8")
        caps = dict.fromkeys(("cgs", "cgd", "cdb"), 0)
        (self.point / "op/circuit.cir").write_text(source, encoding="utf-8")
        (self.point / "ac/circuit.cir").write_text(build_variant(source, caps, (80, 1, 1e10)), encoding="utf-8")
        (self.point / "op/circuit.raw").write_text(
            "Title: synthetic test fixture\nPlotname: Operating Point\nFlags: real\n"
            "No. Variables: 6\nNo. Points: 1\nVariables:\n"
            "0 V(d) voltage\n1 V(g) voltage\n2 V(s) voltage\n3 V(supply) voltage\n"
            "4 Id(M1) device_current\n5 I(VDD) device_current\nValues:\n0 4 2 0 5 0.0005 -0.0005\n",
            encoding="utf-8")
        self.row = {"RD_ohm": 2000, "VBIAS_V": 2, "gain_real_V_per_V": -2,
                    "bandwidth_Hz": None, "power_W": .0025, "status": "valid",
                    "VG_V": 2, "VD_V": 4, "VS_V": 0, "ID_A": .0005,
                    "VGS_V": 2, "VDS_V": 4, "VTO_V": 1, "saturation_margin_V": 3,
                    "region": "saturation",
                    "result_directory": str(self.point)}
        self.write(self.point / "result.json", {"summary": self.row,
                   "parameters": parse_circuit(source)["parameters"], "capacitances_F": caps,
                   "ac": {"samples": [{"frequency_Hz": 1, "magnitude_dB": 6, "phase_deg": 180}]}})
        self.write(self.directory / "summary.json", {"completed": True, "execution_success": True,
                   "rows": [self.row], "counts": {"valid": 1, "invalid_region": 0}})
        self.write(self.directory / "manifest.json", {"capacitance_note": "</script><script>not executable</script>"})
        for name in ("rd_sweep.csv", "vbias_sweep.csv"):
            (self.directory / name).write_text("synthetic fixture", encoding="utf-8")

    def write(self, path, value):
        path.write_text(json.dumps(value), encoding="utf-8")

    def test_export_preserves_source_values_and_is_self_contained(self):
        destination, count = build(self.directory / "viewer", {"illustrative": self.directory, "zero": self.directory})
        self.assertEqual(count, 2)
        html = destination.read_text(encoding="utf-8")
        encoded = re.search(r'<script id="workbenchData" type="application/json"[^>]*>(.*?)</script>', html, re.S)[1]
        self.assertNotIn("<", encoded)
        exported = json.loads(encoded)
        row = exported["cases"]["illustrative"]["rows"][0]
        self.assertEqual(row["gain_real_V_per_V"], -2)
        self.assertIsNone(row["bandwidth_Hz"])
        self.assertEqual(row["response"], [[1, 6, 180]])
        self.assertEqual(row["engineering"]["MOSFET"]["VT_V"], 1)
        self.assertEqual(row["engineering"]["MOSFET"]["VOV_V"], 1)
        self.assertEqual(row["engineering"]["DC"]["VD_V"], 4)
        self.assertEqual(len(row["circuit"]["components"]), 5)
        self.assertEqual(len(row["netlists"]["op_sha256"]), 64)
        self.assertNotIn("result_directory", row)
        self.assertNotRegex(html, r'<script[^>]+src=|<link[^>]+href="https?://')
        self.assertNotIn("__APP__", html)
        self.assertIn('data-viewer="ready"', html)
        self.assertNotIn("__BUILD_STATE__", html)

    def test_disagreeing_summary_is_rejected(self):
        record = json.loads((self.directory / "summary.json").read_text())
        record["rows"][0]["power_W"] = 10
        self.write(self.directory / "summary.json", record)
        with self.assertRaisesRegex(ValueError, "disagreement"):
            load_case(self.directory, self.directory / "viewer")

    def test_export_cannot_escape_workspace(self):
        with self.assertRaises(ValueError):
            workspace_path(ROOT.parent / "outside-project")

    def test_raw_dc_disagreement_is_rejected_even_if_json_summaries_agree(self):
        path = self.point / "op/circuit.raw"
        path.write_text(path.read_text().replace("0 4 2 0 5", "0 3 2 0 5"))
        with self.assertRaisesRegex(ValueError, "Raw DC / summary disagreement"):
            load_case(self.directory, self.directory / "viewer")

    def test_actual_netlist_parameters_and_capacitances_are_checked(self):
        for field, value in (("parameters", {}), ("capacitances_F", {"cgs": 1e-12, "cgd": 0, "cdb": 0})):
            with self.subTest(field=field):
                path = self.point / "result.json"
                original = path.read_text()
                record = json.loads(original)
                record[field] = value
                self.write(path, record)
                with self.assertRaisesRegex(ValueError, "Actual netlist"):
                    load_case(self.directory, self.directory / "viewer")
                path.write_text(original)

    def test_divergent_dc_ac_topologies_fail_closed(self):
        path = self.point / "ac/circuit.cir"
        path.write_text(path.read_text().replace(".end", "C_cgs g s 1e-12\n.end"))
        with self.assertRaisesRegex(ValueError, "different circuits"):
            load_case(self.directory, self.directory / "viewer")

    def test_source_directory_and_template_have_safe_entry_guidance(self):
        index = (ROOT / "ui/index.html").read_text(encoding="utf-8-sig")
        self.assertIn("../demo/static/index.html", index)
        self.assertNotIn("__STYLES__", index)
        template = (ROOT / "ui/workbench.template.html").read_text(encoding="utf-8")
        self.assertIn('data-viewer="__BUILD_STATE__"', template)
        self.assertIn("template-warning", template)
        self.assertIn('if(document.documentElement.dataset.viewer', template)
        self.assertNotIn("../outputs/", index)
        self.assertNotIn("打开工作台.cmd", index)
        self.assertNotIn("<script", index.lower())
        demo = (ROOT/"demo/static/index.html").read_text("utf-8")
        self.assertIn('class="showcase-candidate-notice"', demo)
        self.assertIn("NOT PUBLISHED", demo)


    def test_technical_graphics_and_embedded_data_excluded_from_translation(self):
        template = (ROOT / "ui/workbench.template.html").read_text(encoding="utf-8")
        for element in ("circuit", "sweepChart", "bodeChart", "workbenchData"):
            tag = re.search(r'<[^>]+id="' + element + r'"[^>]*>', template)[0]
            self.assertIn('translate="no"', tag)
        destination, _ = build(self.directory / "viewer", {"illustrative": self.directory, "zero": self.directory})
        html = destination.read_text(encoding="utf-8")
        self.assertIn('class="circuit notranslate" translate="no"', html)




class ExplicitLegacyInputTests(unittest.TestCase):
    def test_cli_missing_inputs_does_not_call_builder(self):
        import build_workbench as target
        from unittest.mock import patch
        with patch.object(target, "build", side_effect=AssertionError("Must not discover history")):
            with self.assertRaises(SystemExit) as caught:
                target.main([])
        self.assertEqual(caught.exception.code, 2)

if __name__ == "__main__":
    unittest.main()

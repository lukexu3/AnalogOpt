"""WP2/WP3 presentation checks. Synthetic fixtures are never simulation evidence."""

import copy
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_analysis_workbench as viewer
import test_workbench_adapter as fixtures
from workbench_adapter import load_experiment
from workbench_schema import ContractError


class Elements(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.ids, self.links, self.scripts = {}, [], []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids[attrs["id"]] = (tag, attrs)
        if tag == "a":
            self.links.append(attrs.get("href"))
        if tag == "script":
            self.scripts.append(attrs)


class AnalysisWorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.fixtures = fixtures.AdapterTests()
        self.fixtures.setUp()
        self.addCleanup(self.fixtures.doCleanups)
        self.workspace = self.fixtures.root
        self.root = self.fixtures.fixture()

    def build(self, name="view", **kwargs):
        return viewer.build(self.workspace / "outputs" / name, self.root, "candidate_000",
                            workspace=self.workspace, **kwargs)

    def canonical(self):
        return load_experiment(self.root, workspace=self.workspace)

    def test_home_and_analysis_routes_are_available_and_future_pages_disabled(self):
        path, _ = self.build()
        dom = Elements(path.read_text(encoding="utf-8"))
        self.assertEqual(dom.ids["openAnalysis"][1]["href"], "#analysis")
        self.assertEqual(dom.ids["homeNav"][1]["href"], "#home")
        self.assertIn("hidden", dom.ids["analysisView"][1])
        self.assertTrue(all("#analysis/" + section in dom.links for section in
                            ("circuit", "dc", "bode", "performance", "evidence")))
        self.assertEqual(path.read_text(encoding="utf-8").count('disabled aria-disabled="true"'), 3)

    def test_selected_identity_and_actual_netlist_inputs_are_preserved(self):
        _, data = self.build()
        record = data["record"]
        expected = self.canonical()["records"][0]
        self.assertEqual(record["identity"], expected["identity"])
        self.assertEqual(record["circuit"]["inputs"], expected["circuit"]["inputs"])
        self.assertEqual(record["circuit"]["recorded_netlist"], expected["circuit"]["recorded_netlist"])
        self.assertEqual(record["circuit"]["recorded_netlist"]["parameters"]["RD"], 2000.)

    def test_dc_values_units_origins_and_model_threshold_are_preserved(self):
        _, data = self.build()
        q = data["record"]["measurements"]
        expected = self.canonical()["records"][0]["measurements"]
        self.assertEqual(q, expected)
        self.assertEqual(q["ID_A"]["unit"], "A")
        self.assertEqual(q["ID_A"]["value_kind"], "measured")
        self.assertEqual(q["VT_V"]["value_kind"], "derived")
        self.assertEqual(q["power_W"]["unit"], "W")

    def test_bode_samples_preserve_frequency_complex_gain_db_and_phase(self):
        _, data = self.build()
        original = self.canonical()["records"][0]["ac_response"]
        self.assertEqual(data["response"]["samples"], [{k: sample[k] for k in
            ("frequency_Hz", "gain_real", "gain_imag", "magnitude_V_per_V", "magnitude_dB", "phase_deg")}
            for sample in original["samples"]])
        self.assertEqual(data["response"]["cutoff"]["upper_3dB_Hz"], original["cutoff"]["upper_3dB_Hz"])
        self.assertEqual(data["response"]["cutoff"]["bracket_Hz"], original["cutoff"]["bracket_Hz"])

    def test_three_objectives_feasibility_and_membership_are_separate(self):
        _, data = self.build()
        opt = data["record"]["optimisation"]
        self.assertIs(opt["feasibility"], True)
        self.assertIs(opt["pareto"]["membership"], True)
        self.assertEqual(set(opt["display_availability"]), {"gain_magnitude_V_per_V", "bandwidth_Hz", "power_W"})
        self.assertEqual(opt["pareto"]["scope"], data["experiment"]["experiment_id"])

    def test_missing_bandwidth_remains_null_and_excluded(self):
        self.root = self.fixtures.fixture(outcomes=("missing",), name="missing_bandwidth")
        _, data = self.build()
        self.assertIsNone(data["record"]["measurements"]["bandwidth_Hz"]["value"])
        self.assertEqual(data["record"]["measurements"]["bandwidth_Hz"]["missing_reason"], "not_found")
        self.assertIs(data["record"]["optimisation"]["feasibility"], False)
        self.assertEqual(data["response"]["cutoff"]["status"], "not_found_within_sweep")

    def test_rejected_dc_without_ac_remains_displayable(self):
        self.root = self.fixtures.fixture(outcomes=("triode",), name="triode_record")
        _, data = self.build()
        self.assertEqual(data["record"]["engineering"]["region"], "triode")
        self.assertIsNone(data["response"])
        self.assertIsNone(data["record"]["measurements"]["gain_dB"]["value"])
        self.assertIs(data["record"]["optimisation"]["feasibility"], False)

    def test_zero_gain_samples_retain_null_db_and_phase(self):
        data = self.canonical()
        record = data["records"][0]
        sample = record["ac_response"]["samples"][-1]
        sample.update(gain_real=0., gain_imag=0., magnitude_V_per_V=0., magnitude_dB=None,
                      phase_deg=None, output_real_V=0., output_imag_V=0.)
        projected = viewer.presentation(data, "candidate_000", self.root, self.workspace / "outputs/view")
        last = projected["response"]["samples"][-1]
        self.assertEqual(last["magnitude_V_per_V"], 0)
        self.assertIsNone(last["magnitude_dB"])
        self.assertIsNone(last["phase_deg"])

    def test_optional_missing_raw_does_not_erase_saved_measurements(self):
        (self.root / "candidate_000/ac/circuit.raw").unlink()
        _, data = self.build()
        artifact = next(a for a in data["evidence"] if a["artifact_id"] == "candidate_000/ac/circuit.raw")
        self.assertEqual(artifact["access_status"], "missing")
        self.assertIsNone(artifact["href"])
        self.assertEqual(data["record"]["measurements"]["gain_magnitude_V_per_V"]["value"], 2.)

    def test_conflicting_source_refuses_export_without_writing_output(self):
        execution = self.root / "candidate_000/ac/execution.json"
        self.fixtures.write(execution, {"process_started": False, "return_code": 0})
        with self.assertRaises(ContractError):
            self.build()
        self.assertFalse((self.workspace / "outputs/view").exists())

    def test_conflicting_feasibility_refuses_export(self):
        data = self.canonical()
        data["records"][0]["measurements"]["bandwidth_Hz"]["value"] = None
        with self.assertRaises(ContractError):
            viewer.presentation(data, "candidate_000", self.root, self.workspace / "outputs/view")

    def test_unknown_membership_is_not_false_when_experiment_is_incomplete(self):
        self.root = self.fixtures.fixture(completed=False, name="incomplete")
        _, data = self.build()
        self.assertIsNone(data["record"]["optimisation"]["pareto"]["membership"])

    def test_no_netlist_does_not_fall_back_to_default_circuit(self):
        self.root = self.fixtures.fixture(outcomes=("budget",), name="no_execution")
        with self.assertRaisesRegex(ValueError, "saved netlist"):
            self.build()

    def test_developer_paths_and_arbitrary_metadata_are_not_embedded(self):
        path = self.root / "manifest.json"
        manifest = self.fixtures.read(path)
        manifest["capacitance_note"] = r"C:\Users\PrivateName\Documents\secret"
        manifest["unused_metadata"] = "</script><script>alert('bad')</script>"
        self.fixtures.write(path, manifest)
        path, data = self.build()
        html = path.read_text(encoding="utf-8")
        self.assertNotIn("PrivateName", html)
        self.assertNotIn("alert('bad')", html)
        self.assertNotRegex(json.dumps(data), r"[A-Za-z]:[\\/]|file://")
        self.assertNotIn(str(self.workspace), html)

    def test_evidence_links_resolve_to_existing_local_originals_only(self):
        path, data = self.build()
        from urllib.parse import unquote
        for artifact in data["evidence"]:
            if artifact["href"] is not None:
                actual = (path.parent / unquote(artifact["href"])).resolve()
                self.assertTrue(actual.is_relative_to(self.root))
                self.assertTrue(actual.is_file())
        self.assertTrue(all(a["artifact_id"].startswith("candidate_000/") or "/" not in a["artifact_id"] for a in data["evidence"]))

    def test_page_is_self_contained_and_embedded_projection_matches_return_value(self):
        path, data = self.build()
        html = path.read_text(encoding="utf-8")
        embedded = re.search(r'<script id="workbenchData"[^>]*>(.*?)</script>', html, re.S)[1]
        self.assertEqual(json.loads(embedded), data)
        self.assertNotIn("<", embedded)
        self.assertNotRegex(html, r'<script[^>]+src=|<link[^>]+href="https?://')
        self.assertTrue(all("src" not in attrs for attrs in Elements(html).scripts))
        self.assertNotIn("__ANALYSIS_APP__", html)

    def test_existing_output_and_history_output_are_never_overwritten(self):
        path, _ = self.build()
        original = path.read_bytes()
        with self.assertRaises(ValueError):
            self.build()
        self.assertEqual(path.read_bytes(), original)
        with self.assertRaises(ValueError):
            viewer.build(self.root / "new-view", self.root, "candidate_000", workspace=self.workspace)

    def test_paths_outside_outputs_and_unknown_candidate_are_rejected(self):
        for output in (self.workspace / "outside", self.workspace / "outputs"):
            with self.assertRaises(ValueError):
                viewer.build(output, self.root, "candidate_000", workspace=self.workspace)
        with self.assertRaises(ValueError):
            viewer.build(self.workspace / "outputs/view", self.root, "candidate_099", workspace=self.workspace)

    def test_build_calls_wp1_adapter_without_simulation_or_ranking(self):
        with patch.object(viewer, "load_experiment", wraps=load_experiment) as loader, \
                patch("optimization.pareto_front", side_effect=AssertionError("No reranking")):
            self.build()
        loader.assert_called_once_with(self.root.resolve(), workspace=self.workspace.resolve())

    def test_same_inputs_produce_identical_html_for_same_output_depth(self):
        first, one = self.build("view_one")
        second, two = self.build("view_two")
        self.assertEqual(one, two)
        self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_cli_help_is_safe(self):
        with self.assertRaises(SystemExit) as exit_status:
            viewer.main(["--help"])
        self.assertEqual(exit_status.exception.code, 0)

    def test_vr03_parameter_groups_and_connection_list_are_present(self):
        path, _ = self.build()
        dom = Elements(path.read_text(encoding="utf-8"))
        for group in ("supplyParameters", "biasParameters", "mosfetParameters", "externalParameters", "inputTable"):
            self.assertIn(group, dom.ids)
        self.assertIn('class="circuit-canvas" tabindex="0"', path.read_text(encoding="utf-8"))

    def test_vr03_direct_derived_and_region_sections_are_separate(self):
        path, _ = self.build()
        html = path.read_text(encoding="utf-8")
        self.assertIn("Direct measurements", html)
        self.assertIn("Derived quantities", html)
        self.assertIn("Operating region", html)
        for identity in ("dcTable", "dcDerivedTable", "dcMargin", "regionExplanation"):
            self.assertIn(identity, Elements(html).ids)
        self.assertIn("not direct RAW measurements", html)

    def test_vr03_grouping_does_not_change_saved_circuit_or_dc_quantities(self):
        _, data = self.build()
        saved = self.canonical()["records"][0]
        self.assertEqual(data["record"]["circuit"]["inputs"], saved["circuit"]["inputs"])
        self.assertEqual(data["record"]["circuit"]["recorded_netlist"], saved["circuit"]["recorded_netlist"])
        for key in ("VG_V", "VD_V", "VS_V", "ID_A", "VT_V", "VOV_V", "saturation_margin_V"):
            self.assertEqual(data["record"]["measurements"][key], saved["measurements"][key])

    def test_vr04_plots_and_fixed_readout_are_keyboard_accessible(self):
        path, _ = self.build()
        dom = Elements(path.read_text(encoding="utf-8"))
        for identity in ("gainPlot", "phasePlot"):
            self.assertEqual(dom.ids[identity][1]["tabindex"], "0")
        for identity in ("bandwidthSummary", "cursorFrequency", "cursorGain", "cursorMagnitude", "cursorPhase"):
            self.assertIn(identity, dom.ids)

    def test_vr04_objectives_and_status_concepts_have_separate_containers(self):
        path, data = self.build()
        dom = Elements(path.read_text(encoding="utf-8"))
        for identity in ("performanceCards", "availabilityStatus", "feasibilityStatus", "paretoStatus"):
            self.assertIn(identity, dom.ids)
        saved = self.canonical()["records"][0]
        self.assertEqual(data["record"]["optimisation"]["feasibility"], saved["optimisation"]["feasibility"])
        self.assertEqual(data["record"]["optimisation"]["pareto"], saved["optimisation"]["pareto"])

    def test_vr05_evidence_overview_groups_and_expandable_details_are_present(self):
        path, _ = self.build()
        html = path.read_text(encoding="utf-8")
        dom = Elements(html)
        for identity in ("evidenceCandidate", "evidenceOrigin", "evidenceAvailability", "verificationScope", "resultTraceability", "evidenceGroups", "identityDetails"):
            self.assertIn(identity, dom.ids)
        self.assertIn('<details class="evidence-trace">', html)
        self.assertIn('<details class="evidence-technical">', html)
        self.assertIn("not independently revalidated", html)
        self.assertIn("not public copies", html)

    def test_vr05_semantic_section_links_keep_correct_target_mapping(self):
        path, _ = self.build()
        dom = Elements(path.read_text(encoding="utf-8"))
        for name, target in (("circuit", "circuitSection"), ("dc", "dcSection"), ("bode", "bodeSection"), ("performance", "performanceSection"), ("evidence", "evidenceSection")):
            self.assertIn("#analysis/" + name, dom.links)
            self.assertIn(target, dom.ids)
        self.assertIn("analysisSections", dom.ids)

    @unittest.skipUnless((viewer.ROOT / "outputs/analysis_workbench_vr03_vr04_20261111_85de60db/index.html").is_file(), "Accepted local VR-04 page not bundled")
    def test_vr05_production_template_preserves_accepted_embedded_bytes(self):
        accepted = (viewer.ROOT / "outputs/analysis_workbench_vr03_vr04_20261111_85de60db/index.html").read_text(encoding="utf-8")
        encoded = re.search(r'<script id="workbenchData"[^>]*>(.*?)</script>', accepted, re.S)[1]
        replacements = {"__DATA__": encoded, "__BUILD_STATE__": "ready"}
        for token, rel in (("__STYLES__", "ui/styles.css"), ("__ANALYSIS_STYLES__", "ui/analysis_workbench.css"), ("__APP__", "ui/app.js"), ("__ANALYSIS_APP__", "ui/analysis_workbench.js")):
            replacements[token] = (viewer.ROOT / rel).read_text(encoding="utf-8")
        rendered = viewer.render_template((viewer.ROOT / "ui/analysis_workbench.template.html").read_text(encoding="utf-8"), replacements)
        after = re.search(r'<script id="workbenchData"[^>]*>(.*?)</script>', rendered, re.S)[1]
        self.assertEqual(encoded, after)
        self.assertEqual(hashlib.sha256(after.encode()).hexdigest(), "ecebf0cf5a69b1697719f012a311b68b9b515f669eaf22143c7f7e88c3d258ac")

    def test_source_template_warns_and_hides_uninitialised_interface(self):
        source = (viewer.ROOT / "ui/analysis_workbench.template.html").read_text(encoding="utf-8")
        dom = Elements(source)
        self.assertIn("sourceTemplateWarning", dom.ids)
        self.assertEqual(dom.ids["sourceTemplateWarning"][1]["role"], "alert")
        self.assertIn("SOURCE TEMPLATE", source)
        self.assertIn("scripts\\build_analysis_workbench.py", source)
        self.assertIn("index.html", source)
        self.assertIn("display:none!important", source)
        self.assertEqual(source.count("if(document.documentElement.dataset.analysisBuild==='ready')"), 2)
        self.assertIn('data-analysis-build="__BUILD_STATE__"', source)

    def test_generated_page_is_ready_without_source_warning_or_placeholders(self):
        path, _ = self.build()
        html = path.read_text(encoding="utf-8")
        self.assertIn('data-analysis-build="ready"', html)
        self.assertNotIn("sourceTemplateWarning", html)
        self.assertNotIn("source-template-warning", html)
        self.assertNotIn("TEMPLATE_ONLY_START", html)
        self.assertNotIn("TEMPLATE_ONLY_END", html)
        self.assertNotRegex(html, r"__(?:STYLES|ANALYSIS_STYLES|DATA|APP|ANALYSIS_APP|BUILD_STATE)__")
        self.assertIn("window.AnalogOptAnalysis", html)

    def test_template_unbalanced_or_reversed_protection_is_rejected(self):
        start, end = "<!-- TEMPLATE_ONLY_START -->", "<!-- TEMPLATE_ONLY_END -->"
        for source in (start + "warning", "warning" + end, end + "warning" + start):
            with self.subTest(source=source), self.assertRaises(ValueError):
                viewer.render_template(source, {})

    def test_template_unknown_build_token_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "placeholder"):
            viewer.render_template("<main>__UNRECOGNISED__</main>", {"__DATA__": "{}"})

    def test_template_removal_and_substitution_remain_single_pass(self):
        source = "<!-- TEMPLATE_ONLY_START -->warning<!-- TEMPLATE_ONLY_END --><main>__DATA__</main>"
        rendered = viewer.render_template(source, {"__DATA__": "__STYLES__", "__STYLES__": "wrong"})
        self.assertEqual(rendered, "<main>__STYLES__</main>")

    def test_home_information_order_and_project_status_categories(self):
        path, _ = self.build()
        html = path.read_text(encoding="utf-8")
        ids = ("homeIdentity", "homeWorkspace", "openAnalysis", "homeCapabilities", "homeDevelopment", "homeDataBoundary")
        positions = [html.index('id="' + value + '"') for value in ids]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("Engineering Workbench", html)
        self.assertIn("Implemented / 已实现", html)
        self.assertIn("Available but not integrated", html)
        self.assertIn("Future Research / 未来研究", html)
        self.assertEqual(html.count('class="capability-index"'), 5)
        self.assertIn("Does not launch simulations", html)
        self.assertIn("Does not run optimisation", html)

    def test_design_palette_has_readable_text_role_contrast(self):
        css = (viewer.ROOT / "ui/analysis_workbench.css").read_text(encoding="utf-8")
        tokens = dict(re.findall(r"--([a-z-]+):\s*(#[0-9a-fA-F]{6})\s*;", css))
        def luminance(colour):
            channels = [int(colour[i:i+2], 16)/255 for i in (1, 3, 5)]
            linear = [c/12.92 if c <= .04045 else ((c+.055)/1.055)**2.4 for c in channels]
            return sum(c*w for c,w in zip(linear, (.2126, .7152, .0722)))
        for front, back in (("text-primary", "surface"), ("text-secondary", "surface"),
                            ("accent", "surface"), ("success", "success-soft"),
                            ("warning", "warning-soft"), ("nav-text", "nav-background"),
                            ("nav-secondary", "nav-background"), ("disabled", "surface")):
            hi, lo = sorted((luminance(tokens[front]), luminance(tokens[back])), reverse=True)
            with self.subTest(front=front, back=back):
                self.assertGreaterEqual((hi+.05)/(lo+.05), 4.5)

    def test_home_entries_are_keyboard_links_and_statuses_have_text(self):
        path, _ = self.build()
        html = path.read_text(encoding="utf-8")
        dom = Elements(html)
        for identity in ("homeNav", "analysisNav", "openAnalysis"):
            self.assertEqual(dom.ids[identity][0], "a")
            self.assertTrue(dom.ids[identity][1]["href"].startswith("#"))
        self.assertIn('aria-labelledby="entryTitle"', html)
        self.assertIn("Read-only", html)
        self.assertIn("Offline", html)
        css = (viewer.ROOT / "ui/analysis_workbench.css").read_text(encoding="utf-8")
        self.assertIn(":focus-visible", css)

    @unittest.skipUnless((viewer.ROOT / "outputs" / viewer.DEFAULT_EXPERIMENT).is_dir(),
                         "Local historical experiment not bundled with a fresh clone")
    def test_real_seed0_candidate_preserves_all_801_samples_and_objectives(self):
        experiment = viewer.ROOT / "outputs" / viewer.DEFAULT_EXPERIMENT
        canonical = load_experiment(experiment)
        before = copy.deepcopy(canonical)
        record = next(r for r in canonical["records"] if r["identity"]["record_id"] == "candidate_001")
        data = viewer.presentation(canonical, "candidate_001", experiment, viewer.ROOT / "outputs/test_view")
        self.assertEqual(len(data["response"]["samples"]), 801)
        for got, saved in zip(data["response"]["samples"], record["ac_response"]["samples"]):
            self.assertEqual(got, {k: saved[k] for k in got})
        self.assertEqual(data["record"]["measurements"], record["measurements"])
        self.assertEqual(data["record"]["circuit"]["recorded_netlist"]["parameters"]["RD"],
                         record["circuit"]["inputs"]["RD"]["value"])
        self.assertIs(data["record"]["optimisation"]["pareto"]["membership"], True)
        self.assertEqual(canonical, before)


@unittest.skipUnless(shutil.which("node"), "Optional installed Node is required for pure JavaScript display probes")
class DisplayMathTests(unittest.TestCase):
    def evidence_data(self):
        with tempfile.TemporaryDirectory(prefix="vr05_synthetic_") as directory:
            factory = fixtures.AdapterTests()
            factory.root = Path(directory)
            source = factory.fixture()
            return viewer.presentation(load_experiment(source, workspace=factory.root), "candidate_000", source, factory.root / "outputs/view")

    def probe(self, expression, data=None):
        module = viewer.ROOT / "ui/analysis_workbench.js"
        code = "const ui=require(" + json.dumps(str(module)) + ");const sampleData=JSON.parse(require('node:fs').readFileSync(0,'utf8'));"
        code += "const result=(" + expression + ");process.stdout.write(JSON.stringify(result));"
        run = subprocess.run([shutil.which("node"), "-e", code], input=json.dumps(data),
                             capture_output=True, text=True, encoding="utf-8", timeout=10, check=True)
        return json.loads(run.stdout)

    def test_nearest_cursor_uses_existing_log_frequency_samples(self):
        result = self.probe("[.1,1,9,31,32,10000,0].map(f=>ui.nearestIndex(sampleData,f))",
                            [{"frequency_Hz": f} for f in (1, 10, 100, 1000)])
        self.assertEqual(result, [0, 0, 1, 1, 2, 3, None])

    def test_keyboard_navigation_is_bounded_and_empty_data_is_unknown(self):
        self.assertEqual(self.probe("[ui.moveIndex(0,'ArrowLeft',801),ui.moveIndex(800,'ArrowRight',801),ui.moveIndex(12,'Home',801),ui.moveIndex(12,'End',801),ui.moveIndex(795,'PageUp',801),ui.moveIndex(0,'Enter',801),ui.moveIndex(0,'End',0)]"),
                         [0, 800, 0, 800, 800, None, None])

    def test_null_samples_break_gain_lines_without_filling_gaps(self):
        self.assertEqual(self.probe("ui.segments(sampleData,'magnitude_dB')", [{"magnitude_dB": v} for v in (0, None, -6, 0)]), [[0], [2, 3]])

    def test_principal_phase_wrap_is_broken_without_unwrapping(self):
        self.assertEqual(self.probe("ui.segments(sampleData,'phase_deg')", [{"phase_deg": v} for v in (179, -179, None, -90)]), [[0], [1], [3]])

    def test_zero_gain_nulls_are_not_plotted_as_zero_db(self):
        self.assertEqual(self.probe("[ui.segments(sampleData,'magnitude_dB'),ui.segments(sampleData,'phase_deg')]",
                                   [{"magnitude_V_per_V": 0, "magnitude_dB": None, "phase_deg": None}]), [[], []])

    def test_axis_ticks_cover_values_and_do_not_replace_them(self):
        result = self.probe("ui.axisRange(sampleData)", [-6.020434, 5.131951, 2.131951])
        self.assertLessEqual(result["low"], -6.020434)
        self.assertGreaterEqual(result["high"], 5.131951)
        self.assertEqual(result["step"], 2)
        self.assertEqual(self.probe("[ui.axisRange([]),ui.nearestIndex([],1)]"), [None, None])

    def test_frequency_labels_preserve_units_at_engineering_boundaries(self):
        self.assertEqual(self.probe("[1,1000,1e6,1e10].map(ui.frequencyLabel)"), ["1 Hz", "1 kHz", "1 MHz", "10 GHz"])

    @unittest.skipUnless((viewer.ROOT / "outputs" / viewer.DEFAULT_EXPERIMENT).is_dir(), "Local historical samples unavailable")
    def test_real_801_samples_have_exact_indices_and_remain_unmodified(self):
        detail = json.loads((viewer.ROOT / "outputs" / viewer.DEFAULT_EXPERIMENT / "candidate_001/result.json").read_text(encoding="utf-8"))
        samples = detail["ac"]["samples"]
        result = self.probe("(()=>{const before=JSON.stringify(sampleData);const gain=ui.segments(sampleData,'magnitude_dB'),phase=ui.segments(sampleData,'phase_deg');return {gain:gain.flat().length,phase:phase.flat().length,index:ui.nearestIndex(sampleData,sampleData[412].frequency_Hz),unchanged:before===JSON.stringify(sampleData)};})()", samples)
        self.assertEqual(result, {"gain": 801, "phase": 801, "index": 412, "unchanged": True})

    def test_vr05_all_original_artifacts_are_grouped_once_without_mutation(self):
        data = self.evidence_data()
        result = self.probe("(()=>{const before=JSON.stringify(sampleData),groups=ui.evidenceGroups(sampleData);return {ids:groups.flatMap(g=>g.items.map(i=>i.artifact.artifact_id)),unchanged:before===JSON.stringify(sampleData)};})()", data)
        self.assertEqual(sorted(result["ids"]), sorted(a["artifact_id"] for a in data["evidence"]))
        self.assertEqual(len(result["ids"]), len(set(result["ids"])))
        self.assertTrue(result["unchanged"])

    def test_vr05_grouping_preserves_original_urls_hashes_and_candidate_owner(self):
        data = self.evidence_data()
        items = self.probe("ui.evidenceGroups(sampleData).flatMap(g=>g.items)", data)
        originals = {a["artifact_id"]: a for a in data["evidence"]}
        for item in items:
            self.assertEqual(item["artifact"], originals[item["artifact"]["artifact_id"]])
            if item["artifact"]["artifact_id"].startswith("candidate_000/"):
                self.assertEqual(item["owner"], "candidate_000")

    def test_vr05_missing_original_stays_missing_with_no_invented_link_or_hash(self):
        data = self.evidence_data()
        artifact = next(a for a in data["evidence"] if a["artifact_id"] == "candidate_000/ac/circuit.raw")
        artifact.update(access_status="missing", content_status="missing", href=None, content_sha256=None)
        result = self.probe("ui.evidenceGroups(sampleData).flatMap(g=>g.items).find(i=>i.artifact.artifact_id==='candidate_000/ac/circuit.raw').artifact", data)
        self.assertEqual(result, artifact)

    def test_vr05_foreign_or_unsupported_sources_remain_unclassified(self):
        data = self.evidence_data()
        data["evidence"].append({"artifact_id": "candidate_999/result.json", "access_status": "missing", "content_status": "missing", "href": None, "content_sha256": None})
        data["evidence"].append({"artifact_id": "notes.txt", "access_status": "missing", "content_status": "missing", "href": None, "content_sha256": None})
        result = self.probe("ui.evidenceGroups(sampleData).find(g=>g.id==='unclassified').items", data)
        self.assertEqual({i["artifact"]["artifact_id"] for i in result}, {"candidate_999/result.json", "notes.txt"})
        self.assertIsNone(next(i for i in result if i["artifact"]["artifact_id"].startswith("candidate_999"))["owner"])

    def test_vr05_netlist_and_metrics_labels_require_supported_relationships(self):
        data = self.evidence_data()
        data["record"]["circuit"]["netlist_status"] = "not_checked"
        result = self.probe("ui.evidenceGroups(sampleData).map(g=>({group:g.id,ids:g.items.map(i=>i.artifact.artifact_id)}))", data)
        classified = {entry["group"]: entry["ids"] for entry in result}
        self.assertIn("candidate_000/op/circuit.cir", classified["unclassified"])
        self.assertIn("metrics_input.json", classified["execution"])

    def test_vr05_visible_section_selection_does_not_write_history_or_modify_positions(self):
        result = self.probe("(()=>{const p=[{name:'circuit',top:-800},{name:'dc',top:-200},{name:'bode',top:100},{name:'evidence',top:1200}],before=JSON.stringify(p);return [ui.sectionForPosition(p,150),ui.sectionForPosition(p,-300),ui.sectionForPosition([],0),before===JSON.stringify(p)];})()")
        self.assertEqual(result, ["bode", "circuit", None, True])

    def test_vr05_active_section_accounts_for_existing_root_scroll_padding(self):
        result = self.probe("(()=>{const p=[{name:'performance',top:-500},{name:'evidence',top:101.34375}];return [ui.sectionForPosition(p,61.09375+24),ui.sectionForPosition(p,61.09375+24,24)];})()")
        self.assertEqual(result, ["performance", "evidence"])

    def test_vr05_repeated_routes_do_not_intercept_modified_or_new_tab_clicks(self):
        result = self.probe("(()=>{const event={button:0,defaultPrevented:false};return [ui.repeatsRoute(event,'#analysis/evidence','#analysis/evidence'),ui.repeatsRoute(event,'#analysis/dc','#analysis/evidence'),ui.repeatsRoute({...event,ctrlKey:true},'#analysis/evidence','#analysis/evidence'),ui.repeatsRoute({...event,button:1},'#analysis/evidence','#analysis/evidence'),ui.repeatsRoute({...event,defaultPrevented:true},'#analysis/evidence','#analysis/evidence')];})()")
        self.assertEqual(result, [True, False, False, False, False])


# This probe uses installed Edge and Node's built-in CDP/WebSocket support only.
# Its synthetic fixture is navigation evidence, never simulation evidence.
_EDGE_NAVIGATION_PROBE = r"""
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const {spawn} = require('node:child_process');
const {pathToFileURL} = require('node:url');
const [target, executable] = process.argv.slice(1);
const base = process.env.ANALOGOPT_BROWSER_RECORD_DIR
  ? path.join(process.env.ANALOGOPT_BROWSER_RECORD_DIR, 'edge-regression-' + process.pid)
  : fs.mkdtempSync(path.join(os.tmpdir(), 'analogopt-edge-'));
fs.mkdirSync(base, {recursive:true});
const result = {mode:process.env.ANALOGOPT_EDGE_VISIBLE_TESTS === '1' ? 'visible' : 'headless',
  fixture:'synthetic, not LTspice', viewports:{}, errors:[]};
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
let proc, socket, sequence = 0;
const pending = new Map();
function send(method, params={}) {
  return new Promise((resolve,reject) => {
    const id=++sequence, timer=setTimeout(()=>{pending.delete(id);reject(Error(method+' timed out'));},15000);
    pending.set(id,{resolve,reject,timer});socket.send(JSON.stringify({id,method,params}));
  });
}
async function evaluate(expression) {
  const r=await send('Runtime.evaluate',{expression,returnByValue:true});
  if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));
  return r.result.value;
}
async function settle() {
  let previous, stable=0;
  for(let i=0;i<200;i++) {
    const p=await evaluate("[scrollY,document.getElementById('analysisSections').scrollLeft]");
    stable=previous&&p.every((v,j)=>Math.abs(v-previous[j])<=.25)?stable+1:0;
    previous=p;if(stable>=10)return;await sleep(50);
  }
  throw Error('Scrolling did not stabilize');
}
async function geometry() {
  return evaluate(`(()=>{
    const rect=e=>{const r=e.getBoundingClientRect();return {top:r.top,bottom:r.bottom,height:r.height,width:r.width}},
      nav=document.getElementById('analysisSections'),n=rect(nav),
      root=getComputedStyle(document.documentElement),e=rect(document.getElementById('evidenceSection')),
      b=document.getElementById('breadcrumb');
    return {hash:location.hash,active:document.documentElement.dataset.currentSection,
      activeLinks:[...nav.querySelectorAll('[aria-current=location]')].map(a=>a.dataset.section),
      scrollY,nav:n,navScrollWidth:nav.scrollWidth,navClientWidth:nav.clientWidth,
      evidence:e,performance:rect(document.getElementById('performanceSection')),
      threshold:n.bottom+24+(parseFloat(root.scrollPaddingTop)||0),
      topbar:rect(document.querySelector('.analysis-topbar')),breadcrumb:rect(b),breadcrumbText:b.textContent,
      breadcrumbLineHeight:parseFloat(getComputedStyle(b).lineHeight),
      pageWidth:document.documentElement.scrollWidth,viewportWidth:innerWidth,smooth:root.scrollBehavior,
      headingVisible:e.top<innerHeight&&e.bottom>n.bottom};
  })()`);
}
async function click(selector) {
  await evaluate(`document.querySelector(${JSON.stringify(selector)}).scrollIntoView({block:'nearest',inline:'nearest'})`);
  await settle();
  if(selector.startsWith('#analysisSections')) {
    const reveal=await evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(selector)}),r=e.getBoundingClientRect(),n=e.closest('#analysisSections').getBoundingClientRect();return {x:(n.left+n.right)/2,y:n.top+20,delta:r.left<n.left||r.right>n.right?(r.left+r.right-n.left-n.right)/2:0};})()`);
    if(Math.abs(reveal.delta)>.5){await send('Input.dispatchMouseEvent',{type:'mouseWheel',x:reveal.x,y:reveal.y,deltaX:reveal.delta,deltaY:0});await settle();}
  }
  const p=await evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(selector)}),r=e.getBoundingClientRect(),
    c=e.closest('#analysisSections')?.getBoundingClientRect()||{left:0,right:innerWidth,top:0,bottom:innerHeight},
    x=(Math.max(1,r.left,c.left)+Math.min(innerWidth-2,r.right,c.right))/2,
    y=(Math.max(1,r.top,c.top)+Math.min(innerHeight-2,r.bottom,c.bottom))/2;
    return {x,y,hit:e.contains(document.elementFromPoint(x,y))};})()`);
  if(!p.hit)throw Error('Click target obscured: '+selector);
  await send('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,x:p.x,y:p.y});
  await send('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,x:p.x,y:p.y});
  await settle();
}
async function boundary(offset) {
  const delta=await evaluate(`(()=>{const n=document.getElementById('analysisSections').getBoundingClientRect(),
    p=parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop)||0;
    return document.getElementById('evidenceSection').getBoundingClientRect().top-(n.bottom+24+p+${offset});})()`);
  const pointer=await evaluate('({x:innerWidth-30,y:200})');
  await send('Input.dispatchMouseEvent',{type:'mouseWheel',...pointer,deltaX:0,deltaY:delta});
  await settle();return geometry();
}
(async()=>{
  const args=['--remote-debugging-port=0','--remote-debugging-address=127.0.0.1',
    '--user-data-dir='+path.join(base,'profile'),'--no-first-run','--no-default-browser-check',
    '--disable-background-networking','--disable-component-update','--disable-sync','--window-size=1500,1100'];
  if(result.mode==='headless')args.push('--headless=new');args.push('about:blank');
  proc=spawn(executable,args,{windowsHide:result.mode==='headless',stdio:['ignore','ignore','ignore'],
    env:{...process.env,TEMP:base,TMP:base}});
  const portFile=path.join(base,'profile','DevToolsActivePort');
  for(let i=0;i<150&&!fs.existsSync(portFile);i++)await sleep(100);
  if(!fs.existsSync(portFile))throw Error('Edge debug endpoint unavailable');
  const port=Number(fs.readFileSync(portFile,'utf8').split(/\r?\n/)[0]);
  const pages=await(await fetch('http://127.0.0.1:'+port+'/json/list')).json();
  socket=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
  await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
  socket.addEventListener('message',event=>{
    const m=JSON.parse(event.data);
    if(m.id&&pending.has(m.id)){const p=pending.get(m.id);pending.delete(m.id);clearTimeout(p.timer);
      m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}
    if(m.method==='Runtime.exceptionThrown')result.errors.push(m.params);
  });
  for(const method of ['Page.enable','Runtime.enable','Network.enable'])await send(method);
  await send('Network.setBlockedURLs',{urls:['http://*','https://*']});
  await send('Network.emulateNetworkConditions',{offline:true,latency:0,downloadThroughput:0,uploadThroughput:0});
  await send('Page.navigate',{url:pathToFileURL(target).href});
  for(let i=0;i<100;i++){if(await evaluate("document.documentElement.dataset.analysisReady==='true'"))break;await sleep(100);}
  for(const [width,height]of [[768,1024],[390,844]]) {
    const v=result.viewports[width]={};
    await send('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false});await settle();
    await click('#homeNav');await click('#openAnalysis');await click('#analysisSections a[data-section=bode]');
    v.bode=await geometry();await click('#analysisSections a[data-section=performance]');v.performance=await geometry();
    const dom=await send('DOM.getDocument'),node=await send('DOM.querySelector',{nodeId:dom.root.nodeId,selector:'#breadcrumb'});
    const ax=await send('Accessibility.getPartialAXTree',{nodeId:node.nodeId,fetchRelatives:true});
    v.fullAccessibleText=ax.nodes.some(n=>n.name?.value===v.performance.breadcrumbText);
    await click('#analysisSections a[data-section=evidence]');v.evidence=await geometry();
    await sleep(700);await settle();v.rechecked=await geometry();
    v.beforeBoundary=await boundary(32);v.afterBoundary=await boundary(-16);
    if(width===390){v.reachable=[];for(const name of ['circuit','dc','bode','performance','evidence']){
      await click('#analysisSections a[data-section='+name+']');const g=await geometry();
      v.reachable.push({requested:name,hash:g.hash,active:g.active,pageWidth:g.pageWidth,viewportWidth:g.viewportWidth});}}
  }
})().catch(error=>{result.failure=String(error);process.exitCode=1;}).finally(async()=>{
  try{if(socket?.readyState===WebSocket.OPEN){await send('Browser.close');socket.close();}}catch(error){result.closeError=String(error);}
  if(proc){for(let i=0;i<80&&proc.exitCode===null;i++)await sleep(100);if(proc.exitCode===null)proc.kill();}
  fs.writeFileSync(path.join(base,'browser-regression.json'),JSON.stringify(result,null,2));
  process.stdout.write(JSON.stringify(result));
});
"""


class EdgeNavigationRegressionTests(unittest.TestCase):
    """Real CSS/layout and scroll events; optional installed browser, no new packages."""

    @classmethod
    def setUpClass(cls):
        import os
        node = shutil.which("node")
        edge = next((p for p in (
            Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles", "")) / "Microsoft/Edge/Application/msedge.exe",
        ) if p.is_file()), None)
        if node is None or edge is None:
            raise unittest.SkipTest("Installed Node and Microsoft Edge are required for browser regression")
        websocket = subprocess.run([node, "-e", "process.exit(typeof WebSocket==='function'?0:1)"],
                                   capture_output=True, timeout=10)
        if websocket.returncode:
            raise unittest.SkipTest("Node with built-in WebSocket support is required")
        temp = tempfile.TemporaryDirectory(prefix="vr06_navigation_synthetic_")
        cls.addClassCleanup(temp.cleanup)
        factory = fixtures.AdapterTests()
        factory.root = Path(temp.name)
        experiment = factory.fixture()
        target, _ = viewer.build(factory.root / "outputs/view", experiment, "candidate_000",
                                 workspace=factory.root)
        browser_env = os.environ.copy()
        browser_env.setdefault("ANALOGOPT_BROWSER_RECORD_DIR", str(factory.root / "browser-record"))
        run = subprocess.run([node, "-e", _EDGE_NAVIGATION_PROBE, str(target), str(edge)],
                             capture_output=True, text=True, encoding="utf-8", timeout=180, env=browser_env)
        if run.returncode:
            raise AssertionError("Edge navigation probe failed:\n" + run.stdout + "\n" + run.stderr)
        cls.browser = json.loads(run.stdout)

    def test_vr06_breadcrumb_stays_one_line_with_full_accessible_path(self):
        for width, v in self.browser["viewports"].items():
            with self.subTest(width=width):
                heights = [v[name]["topbar"]["height"] for name in ("bode", "performance", "evidence")]
                self.assertLessEqual(max(heights) - min(heights), .5)
                self.assertLessEqual(v["performance"]["breadcrumb"]["height"],
                                     v["performance"]["breadcrumbLineHeight"] + .5)
                self.assertEqual(v["performance"]["breadcrumbText"],
                                 "Workbench / Circuit Analysis / candidate_000 / performance")
                self.assertTrue(v["fullAccessibleText"])

    def test_vr06_evidence_is_active_after_smooth_scroll_stabilizes(self):
        for width, v in self.browser["viewports"].items():
            with self.subTest(width=width):
                for name in ("evidence", "rechecked"):
                    self.assertEqual(v[name]["hash"], "#analysis/evidence")
                    self.assertEqual(v[name]["active"], "evidence")
                    self.assertEqual(v[name]["activeLinks"], ["evidence"])
                    self.assertTrue(v[name]["headingVisible"])
                    self.assertEqual(v[name]["smooth"], "smooth")
                self.assertEqual(v["evidence"]["scrollY"], v["rechecked"]["scrollY"])
        self.assertEqual(self.browser["errors"], [])

    def test_vr06_adjacent_section_switches_only_after_crossing_boundary(self):
        for width, v in self.browser["viewports"].items():
            with self.subTest(width=width):
                before, after = v["beforeBoundary"], v["afterBoundary"]
                self.assertGreater(before["evidence"]["top"], before["threshold"] + 8)
                self.assertEqual(before["active"], "performance")
                self.assertLessEqual(after["evidence"]["top"], after["threshold"])
                self.assertEqual(after["active"], "evidence")

    def test_vr06_manual_scroll_changes_active_section_without_rewriting_hash(self):
        for width, v in self.browser["viewports"].items():
            with self.subTest(width=width):
                self.assertEqual(v["beforeBoundary"]["hash"], "#analysis/evidence")
                self.assertEqual(v["beforeBoundary"]["active"], "performance")
                self.assertLess(v["beforeBoundary"]["scrollY"], v["evidence"]["scrollY"])

    def test_vr06_mobile_has_no_page_overflow_and_all_sections_are_reachable(self):
        v = self.browser["viewports"]["390"]
        self.assertGreater(v["evidence"]["navScrollWidth"], v["evidence"]["navClientWidth"])
        self.assertEqual(len(v["reachable"]), 5)
        for state in v["reachable"]:
            with self.subTest(section=state["requested"]):
                self.assertEqual(state["hash"], "#analysis/" + state["requested"])
                self.assertEqual(state["active"], state["requested"])
                self.assertLessEqual(state["pageWidth"], state["viewportWidth"] + 1)





class ExplicitAnalysisInputTests(unittest.TestCase):
    def test_missing_experiment_rejected_without_loading(self):
        import build_analysis_workbench as target
        with tempfile.TemporaryDirectory(prefix="explicit_analysis_synthetic_") as t:
            root = Path(t)
            with patch.object(target, "load_experiment", side_effect=AssertionError("Must not discover history")):
                with self.assertRaisesRegex(ValueError, "explicit"):
                    target.build(root/"outputs/view", workspace=root)
            self.assertFalse((root/"outputs").exists())

if __name__ == "__main__":
    unittest.main()

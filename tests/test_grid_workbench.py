"""WP4-A saved-result export tests; fixtures are synthetic, never SPICE evidence."""

import copy
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import build_grid_workbench as grid
import build_analysis_workbench as analysis
import test_workbench_adapter as fixtures
from workbench_adapter import load_experiment
from workbench_schema import ContractError


def embedded(path, name):
    return json.loads(re.search(r'<script id="' + name + r'"[^>]*>(.*?)</script>',
                               path.read_text(encoding='utf-8'), re.S)[1])


class GridWorkbenchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='wp4a_synthetic_')
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.factory = fixtures.AdapterTests()
        self.factory.root = self.workspace
        self.source = self.factory.fixture('grid', ('valid','missing','triode','cutoff'), name='synthetic_grid')
        guard = patch('subprocess.Popen', side_effect=AssertionError('Export must not launch a process'))
        guard.start();self.addCleanup(guard.stop)

    def build(self, name='view', **kwargs):
        return grid.build(self.workspace/'outputs'/name, self.source, workspace=self.workspace, **kwargs)

    def canonical(self):
        return load_experiment(self.source, workspace=self.workspace)

    def test_all_saved_candidates_and_identity_are_retained(self):
        page, data = self.build()
        canonical = self.canonical()
        self.assertEqual(len(data['records']),4)
        self.assertEqual([r['identity'] for r in data['records']], [r['identity'] for r in canonical['records']])
        self.assertEqual(embedded(page,'gridData'),data)
        self.assertEqual(data['experiment']['saved_front_ids'],canonical['experiments'][0]['saved_front_ids'])

    def test_all_candidate_pages_use_existing_analysis_projection(self):
        page, data = self.build()
        expected = {r['identity']['record_id']:r for r in self.canonical()['records']}
        for row in data['records']:
            target = page.parent/row['analysis_href'].split('#')[0]
            detail = embedded(target,'workbenchData')
            record = expected[row['identity']['record_id']]
            self.assertEqual(detail['record']['measurements'],record['measurements'])
            self.assertEqual(detail['record']['circuit']['recorded_netlist'],record['circuit']['recorded_netlist'])
            self.assertEqual(detail['record']['optimisation']['pareto'],record['optimisation']['pareto'])
            if record['ac_response'] is None:
                self.assertIsNone(detail['response'])
            else:
                self.assertEqual(detail['response']['cutoff']['bracket_Hz'],record['ac_response']['cutoff'].get('bracket_Hz'))
                self.assertEqual(len(detail['response']['samples']),len(record['ac_response']['samples']))

    def test_saved_values_units_availability_and_input_parameters_are_copied(self):
        _, data = self.build()
        for row, original in zip(data['records'],self.canonical()['records']):
            for key in grid.METRICS:
                self.assertEqual(row['measurements'][key],original['measurements'][key])
            self.assertEqual(row['parameters'],{k:original['circuit']['inputs'][k] for k in ('RD','VBIAS')})
            self.assertEqual(row['optimisation'],original['optimisation'])

    def test_missing_bandwidth_is_null_not_a_fabricated_objective(self):
        _, data = self.build()
        row = data['records'][1]
        self.assertEqual(row['engineering']['bandwidth_status'],'not_found_within_sweep')
        self.assertIsNone(row['measurements']['bandwidth_Hz']['value'])
        self.assertFalse(row['optimisation']['display_availability']['bandwidth_Hz'])
        self.assertFalse(row['optimisation']['feasibility'])
        self.assertTrue(row['optimisation']['display_availability']['gain_magnitude_V_per_V'])
        self.assertIsNone(row['optimisation']['source_observation'])

    def test_triode_cutoff_and_skipped_ac_keep_recorded_semantics(self):
        _, data = self.build()
        for row, region in zip(data['records'][2:],('triode','cutoff')):
            self.assertEqual(row['engineering']['region'],region)
            self.assertEqual(row['engineering']['source_status'],'invalid_region')
            self.assertFalse(row['analyses']['ac']['source_executed'])
            self.assertFalse(row['optimisation']['feasibility'])
            self.assertIsNone(row['measurements']['gain_magnitude_V_per_V']['value'])
            self.assertTrue(row['engineering']['exclusion_reasons'])

    def test_actual_zero_power_is_not_changed_to_missing(self):
        _, data = self.build()
        q = data['records'][3]['measurements']['power_W']
        self.assertEqual(q['value'],0.)
        self.assertEqual(q['availability'],'available')

    def test_saved_pareto_membership_is_not_recomputed(self):
        source = self.factory.fixture('grid', ('valid','valid'), name='saved_subset')
        summary = self.factory.read(source/'summary.json')
        front = self.factory.read(source/'pareto.json')
        # Deliberately selected saved front in a synthetic fixture; exporter is not a ranker.
        front['candidate_ids'] = [front['candidate_ids'][0]]
        front['points'] = [front['points'][0]]
        summary['pareto_ids'] = front['candidate_ids']
        self.factory.write(source/'summary.json',summary);self.factory.write(source/'pareto.json',front)
        with patch('optimization.pareto_front',side_effect=AssertionError('No reranking')):
            _, data = grid.build(self.workspace/'outputs/subset',source,workspace=self.workspace)
        self.assertEqual([r['optimisation']['pareto']['membership'] for r in data['records']],[True,False])

    def test_incomplete_front_remains_unknown_not_false(self):
        source = self.factory.fixture('grid', ('valid',),completed=False,name='incomplete_grid')
        _, data = grid.build(self.workspace/'outputs/incomplete',source,workspace=self.workspace)
        self.assertNotEqual(data['experiment']['front_completeness'],'complete')
        self.assertIsNone(data['records'][0]['optimisation']['pareto']['membership'])

    def test_budget_exhausted_without_netlist_stays_in_overview_without_fake_analysis(self):
        source = self.factory.fixture('grid', ('budget',), name='unexecuted_grid')
        page, data = grid.build(self.workspace/'outputs/budget',source,workspace=self.workspace)
        row = data['records'][0]
        self.assertIsNone(row['analysis_href'])
        self.assertIsNone(row['engineering']['region'])
        self.assertIsNone(row['measurements']['power_W']['value'])
        self.assertFalse((page.parent/'candidates').exists())

    def test_shared_and_candidate_evidence_links_resolve_to_correct_originals(self):
        page, data = self.build()
        for record in data['records']:
            target = page.parent/record['analysis_href'].split('#')[0]
            for artifact in embedded(target,'workbenchData')['evidence']:
                if artifact['href'] is not None:
                    actual = (target.parent/unquote(artifact['href'])).resolve()
                    self.assertEqual(actual,self.source/artifact['artifact_id'])
                    self.assertTrue(actual.is_file())
        for artifact in data['evidence']:
            if artifact['href'] is not None:
                self.assertEqual((page.parent/unquote(artifact['href'])).resolve(),self.source/artifact['artifact_id'])

    def test_missing_raw_is_retained_without_breaking_saved_measurements(self):
        (self.source/'candidate_000/ac/circuit.raw').unlink()
        page, _ = self.build()
        detail = embedded(page.parent/'candidates/candidate_000/index.html','workbenchData')
        artifact = next(a for a in detail['evidence'] if a['artifact_id']=='candidate_000/ac/circuit.raw')
        self.assertEqual(artifact['access_status'],'missing');self.assertIsNone(artifact['href'])
        self.assertEqual(detail['record']['measurements']['gain_magnitude_V_per_V']['value'],2.)

    def test_grid_detail_home_and_return_links_preserve_selected_identity(self):
        page, data = self.build()
        for row in data['records']:
            target = page.parent/row['analysis_href'].split('#')[0]
            html = target.read_text(encoding='utf-8')
            self.assertIn('id="homeNav" href="../../index.html#home"',html)
            self.assertIn('href="../../index.html#grid/'+row['identity']['record_id']+'"',html)
            self.assertEqual(embedded(target,'workbenchData')['experiment']['source_format'],'grid')

    def test_overview_is_offline_has_semantic_navigation_and_all_objective_plots(self):
        page, _ = self.build()
        html = page.read_text(encoding='utf-8')
        self.assertNotRegex(html,r'<script[^>]+src=|<link[^>]+href="https?://')
        for name in ('gridHomeNav','gridResultsNav','openGrid','gainBandwidthPlot','gainPowerPlot','bandwidthPowerPlot','candidateTable','openCandidateAnalysis'):
            self.assertIn('id="'+name+'"',html)
        self.assertIn("event.key==='Enter'",html)
        self.assertIn(':focus-visible',html)
        self.assertNotIn('grid-template-warning',html)
        self.assertNotIn('__GRID_APP__',html)

    def test_source_template_protection_is_not_an_apparently_running_page(self):
        html = (grid.ROOT/'ui/grid_workbench.template.html').read_text(encoding='utf-8')
        self.assertIn('SOURCE TEMPLATE',html)
        self.assertIn('display:none!important',html)
        self.assertIn("if(document.documentElement.dataset.gridBuild==='ready')",html)

    def test_export_does_not_mutate_canonical_or_history(self):
        before = {p.relative_to(self.source):p.read_bytes() for p in self.source.rglob('*') if p.is_file()}
        canonical = self.canonical();original = copy.deepcopy(canonical)
        grid.overview(canonical,self.source,self.workspace/'outputs/view')
        self.assertEqual(canonical,original)
        self.build()
        self.assertEqual(before,{p.relative_to(self.source):p.read_bytes() for p in self.source.rglob('*') if p.is_file()})

    def test_conflicts_fail_before_any_output_is_created(self):
        path = self.source/'candidate_000/ac/execution.json'
        self.factory.write(path,{'process_started':False,'return_code':0})
        with self.assertRaises(ContractError):self.build()
        self.assertFalse((self.workspace/'outputs/view').exists())

    def test_existing_output_outside_paths_and_source_overlap_are_refused(self):
        page, _ = self.build();before = page.read_bytes()
        with self.assertRaises(ValueError):self.build()
        self.assertEqual(page.read_bytes(),before)
        for output in (self.workspace/'outside',self.workspace/'outputs',self.source/'nested'):
            with self.assertRaises(ValueError):grid.build(output,self.source,workspace=self.workspace)

    def test_other_source_formats_are_not_silently_accepted(self):
        random = self.factory.fixture('random',name='random')
        with self.assertRaisesRegex(ValueError,'Grid'):grid.build(self.workspace/'outputs/random',random,workspace=self.workspace)

    def test_same_depth_output_is_reproducible(self):
        one, data1 = self.build('one');two, data2 = self.build('two')
        self.assertEqual(data1,data2);self.assertEqual(one.read_bytes(),two.read_bytes())
        for relative in (Path('candidates/candidate_000/index.html'),Path('candidates/candidate_002/index.html')):
            self.assertEqual((one.parent/relative).read_bytes(),(two.parent/relative).read_bytes())

    def test_public_projection_rejects_absolute_metadata(self):
        with self.assertRaises(ValueError):grid.encoded({'unexpected':r'C:\Users\Private\secret'})
        self.assertNotIn('<',grid.encoded({'text':'</script>'}))

    def test_cli_help_never_launches_or_creates_an_experiment(self):
        with self.assertRaises(SystemExit) as caught:grid.main(['--help'])
        self.assertEqual(caught.exception.code,0)


    def test_grid_reading_order_titles_and_shape_legends(self):
        text = (grid.ROOT/'ui/grid_workbench.template.html').read_text('utf-8')
        ids = ['comparisonTitle', 'selectionPanel', 'candidateTableTitle', 'gridDetails']
        positions = [text.index('id="'+name+'"') for name in ids]
        self.assertEqual(positions, sorted(positions))
        for title in ('Gain vs. Bandwidth', 'Gain vs. DC Power', 'Bandwidth vs. DC Power'):
            self.assertIn(title, text)
        self.assertEqual(text.count('class="legend-symbol"'), 12)
        self.assertIn('grid-results-presentation', text)
        css = (grid.ROOT/'ui/grid_workbench.css').read_text('utf-8')
        suffix = css.split('/* Grid reading hierarchy and chart annotations; saved coordinates are unchanged. */', 1)[1]
        self.assertTrue(all(line.startswith('.grid-workbench.grid-results-presentation ')
                            for line in suffix.splitlines() if line.strip()))
        self.assertIn('class="grid-point pareto"', text)
        self.assertIn('class="grid-point excluded"', text)
        self.assertIn('class="selection-ring"', text)
        self.assertIn('not necessarily (0, 0)', text)
        self.assertIn('missing values are not zero', text)
        self.assertIn('<details id="selectionDetails"', text)
        self.assertIn('<details id="gridDetails"', text)
        self.assertLess(text.index('id="selectionDetails"'), text.index('id="selectionExecution"'))


    @unittest.skipUnless((grid.ROOT/'outputs'/grid.DEFAULT_EXPERIMENT).is_dir(),'Private historical evidence is not bundled')
    def test_real_grid_preserves_64_candidates_24_saved_members_and_measurements(self):
        source = grid.ROOT/'outputs'/grid.DEFAULT_EXPERIMENT
        canonical = load_experiment(source)
        with patch('optimization.pareto_front',side_effect=AssertionError('No reranking')):
            data = grid.overview(canonical,source,grid.ROOT/'outputs/unused_test_destination')
        self.assertEqual(len(data['records']),64)
        self.assertEqual(sum(r['optimisation']['pareto']['membership'] is True for r in data['records']),24)
        for projected, original in zip(data['records'],canonical['records']):
            for key in grid.METRICS:self.assertEqual(projected['measurements'][key],original['measurements'][key])

    @unittest.skipUnless((grid.ROOT/'outputs'/analysis.DEFAULT_EXPERIMENT).is_dir(),'Private historical evidence is not bundled')
    def test_original_random_projection_remains_byte_identical(self):
        source = grid.ROOT/'outputs'/analysis.DEFAULT_EXPERIMENT
        data = analysis.presentation(load_experiment(source),'candidate_001',source,grid.ROOT/'outputs/unused_test_destination')
        self.assertEqual(hashlib.sha256(grid.encoded(data).encode()).hexdigest(),
                         'ecebf0cf5a69b1697719f012a311b68b9b515f669eaf22143c7f7e88c3d258ac')


@unittest.skipUnless(shutil.which('node'),'Optional existing Node required for JavaScript display probes')
class GridDisplayTests(unittest.TestCase):
    def probe(self, expression):
        script = 'const ui=require('+json.dumps(str(grid.ROOT/'ui/grid_workbench.js'))+');process.stdout.write(JSON.stringify('+expression+'));'
        run = subprocess.run([shutil.which('node'),'-e',script],capture_output=True,text=True,encoding='utf-8',check=True,timeout=10)
        return json.loads(run.stdout)

    def test_plot_pairs_preserve_zero_and_exclude_null_or_unavailable(self):
        result = self.probe("(()=>{const q=(value,availability='available')=>({value,availability}),r=(x,y)=>({measurements:{x,y}});return ui.plotRecords([r(q(0),q(2)),r(q(null),q(3)),r(q(4,'unavailable'),q(5))],'x','y').map(r=>[ui.value(r,'x'),ui.value(r,'y')]);})()")
        self.assertEqual(result,[[0,2]])

    def test_filters_use_saved_flags_not_objective_ranking(self):
        result = self.probe("(()=>{const r={optimisation:{feasibility:false,pareto:{membership:null}}};return ['all','pareto','feasible','excluded'].map(f=>ui.matches(r,f));})()")
        self.assertEqual(result,[True,False,False,True])

    def test_true_false_unknown_membership_remain_distinct(self):
        result = self.probe("[true,false,null].map(m=>ui.matches({optimisation:{feasibility:true,pareto:{membership:m}}},'pareto'))")
        self.assertEqual(result,[True,False,False])

    def test_unrecorded_provenance_is_not_falsely_labelled_synthetic(self):
        result = self.probe("['ltspice','synthetic_fixture','not_recorded',null].map(ui.evidenceKindLabel)")
        self.assertIn('Saved LTspice',result[0])
        self.assertIn('SYNTHETIC',result[1])
        for item in result[2:]:
            self.assertIn('not recorded',item)
            self.assertNotIn('SYNTHETIC',item)

    def test_analysis_view_preserves_the_same_provenance_distinction(self):
        script = 'const ui=require('+json.dumps(str(grid.ROOT/'ui/analysis_workbench.js'))+');process.stdout.write(JSON.stringify(ui.evidenceKindLabel("not_recorded")));'
        run = subprocess.run([shutil.which('node'),'-e',script],capture_output=True,text=True,encoding='utf-8',check=True,timeout=10)
        self.assertIn('not recorded',json.loads(run.stdout))
        self.assertNotIn('SYNTHETIC',json.loads(run.stdout))





    def test_point_readout_keeps_values_units_and_ranking_states_separate(self):
        text = self.probe("(()=>{const q=v=>({availability:'available',value:v});return ui.describePoint({identity:{record_id:'candidate_007'},measurements:{x:q(0),y:q(5e6)},optimisation:{feasibility:false,pareto:{membership:null}},engineering:{source_status:'valid'}},'x','y',1,1e-6,'Gain / V/V','Bandwidth / MHz');})()")
        self.assertIn('candidate_007', text)
        self.assertIn('Gain / V/V: 0', text)
        self.assertIn('Bandwidth / MHz: 5', text)
        self.assertIn('feasible: No', text)
        self.assertIn('saved Pareto: Unknown', text)

    def test_point_readout_does_not_replace_missing_coordinates_with_zero(self):
        text = self.probe("ui.describePoint({identity:{record_id:'candidate_008'},measurements:{x:{availability:'unavailable',value:null},y:{availability:'available',value:.002}},optimisation:{feasibility:null,pareto:{membership:false}},engineering:{}},'x','y',1,1000,'Gain / V/V','DC power / mW')")
        self.assertIn('Gain / V/V: Unavailable', text)
        self.assertIn('DC power / mW: 2', text)
        self.assertIn('feasible: Unknown', text)
        self.assertIn('saved Pareto: No', text)


    def test_evidence_packaging_labels_and_links_keep_source_missing_distinct(self):
        # Synthetic evidence states exercise production JS; no original files are opened.
        expression = "(()=>{const cases=[{packaging_status:'Not Packaged',access_status:'available',href:'must-not-open.cir'},{packaging_status:'Source Missing',access_status:'missing',href:'must-not-open.cir'},{packaging_status:'Unknown',access_status:'available',href:'must-not-open.cir'},{packaging_status:'Packaged',access_status:'available',href:'netlist.cir'},{packaging_status:'Packaged',access_status:'available',href:null},{access_status:'available',href:'original.cir'},{access_status:'missing',href:null},{packaging_status:'unexpected',access_status:'available',href:'must-not-open.cir'},{access_status:'available',href:null}];return cases.map(ui.evidencePresentation);})()"
        code='const ui=require('+json.dumps(str(grid.ROOT/'ui/grid_workbench.js'))+');process.stdout.write(JSON.stringify('+expression+'));'
        run=subprocess.run([shutil.which('node'),'-e',code],capture_output=True,text=True,encoding='utf-8',check=True,timeout=10)
        self.assertEqual(json.loads(run.stdout), [{'label': 'Not Packaged / 未打包', 'href': None}, {'label': 'Source Missing / 源缺失', 'href': None}, {'label': 'Unknown / 未知', 'href': None}, {'label': 'Packaged / 已打包', 'href': 'netlist.cir'}, {'label': 'Packaged / 已打包', 'href': None}, {'label': 'Available / 可用', 'href': 'original.cir'}, {'label': 'Source Missing / 源缺失', 'href': None}, {'label': 'Unknown / 未知', 'href': None}, {'label': 'Available / 可用', 'href': None}])


class ExplicitGridInputTests(unittest.TestCase):
    def test_missing_experiment_rejected_without_loading(self):
        import build_grid_workbench as target
        with tempfile.TemporaryDirectory(prefix="explicit_grid_synthetic_") as t:
            root = Path(t)
            with patch.object(target, "load_experiment", side_effect=AssertionError("Must not discover history")):
                with self.assertRaisesRegex(ValueError, "explicit"):
                    target.build(root/"outputs/view", workspace=root)
            self.assertFalse((root/"outputs").exists())

if __name__=='__main__':unittest.main()

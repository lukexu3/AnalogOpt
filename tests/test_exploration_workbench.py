"""Phase 2A navigation/export tests. Generated fixtures are explicitly synthetic."""
import copy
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
import build_exploration_workbench as exploration
import test_workbench_adapter as fixtures
from workbench_adapter import load_experiment
from workbench_schema import ContractError


def embedded(path, name):
    return json.loads(re.search(r'<script id="'+name+r'"[^>]*>(.*?)</script>', path.read_text(encoding='utf-8'), re.S)[1])


class ExplorationWorkbenchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='saved_scans_synthetic_')
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.factory = fixtures.AdapterTests()
        self.factory.root = self.workspace
        self.source = self.factory.fixture('phase2a', ('valid','triode'), name='scan_a')
        self.other = self.factory.fixture('phase2a', ('valid','cutoff'), name='scan_b')
        self.grid = self.factory.fixture('grid', ('valid','missing','triode','cutoff'), name='grid_c')
        guard = patch('subprocess.Popen', side_effect=AssertionError('Saved-data export cannot launch processes'))
        guard.start(); self.addCleanup(guard.stop)

    def build(self, name='view', *, include_grid=True, sources=None):
        return exploration.build(self.workspace/'outputs'/name, sources or [self.source,self.other],
                                 self.grid, include_grid=include_grid, workspace=self.workspace)

    def test_two_experiments_keep_duplicate_point_names_separate(self):
        page, data = self.build()
        self.assertEqual(embedded(page,'explorationData'), data)
        keys = [(r['identity']['experiment_id'],r['identity']['record_id']) for e in data['experiments'] for r in e['records']]
        self.assertEqual(len(set(keys)),4)
        self.assertEqual([key[1] for key in keys],['rd_000','vbias_000']*2)

    def test_saved_sweep_variable_and_original_pointer_are_used(self):
        _, data = self.build()
        for e in data['experiments']:
            self.assertEqual([r['sweep']['variable'] for r in e['records']],['RD','VBIAS'])
            self.assertEqual([r['sweep']['source_ref']['pointer'] for r in e['records']],['/rows/0/sweep_variable','/rows/1/sweep_variable'])

    def test_parameters_measurements_and_unknown_optimisation_are_unmodified(self):
        _, data = self.build()
        for source, e in zip([self.source,self.other],data['experiments']):
            canonical = load_experiment(source, workspace=self.workspace)
            for r, old in zip(e['records'],canonical['records']):
                self.assertEqual(r['measurements'],old['measurements'])
                self.assertEqual(r['parameters'],{k:old['circuit']['inputs'][k] for k in ('RD','VBIAS')})
                self.assertEqual(r['optimisation'],old['optimisation'])
                self.assertIsNone(r['optimisation']['feasibility'])
                self.assertIsNone(r['optimisation']['pareto']['membership'])

    def test_rejected_scan_retains_saved_diagnostic_ac(self):
        page,data = self.build()
        for e,region in zip(data['experiments'],['triode','cutoff']):
            r=e['records'][1]; detail=embedded(page.parent/r['analysis_href'].split('#')[0],'workbenchData')
            self.assertEqual(r['engineering']['region'],region)
            self.assertEqual(r['engineering']['display_usage'],'diagnostic')
            self.assertIsNotNone(detail['response'])
            self.assertIsNone(detail['record']['optimisation']['feasibility'])
            if region=='cutoff':
                self.assertEqual(detail['response']['samples'][0]['magnitude_V_per_V'],0.)
                self.assertIsNone(detail['response']['samples'][0]['magnitude_dB'])

    def test_every_scan_detail_preserves_dc_response_and_saved_cutoff(self):
        page,data=self.build()
        for source,e in zip([self.source,self.other],data['experiments']):
            canonical=load_experiment(source,workspace=self.workspace)
            for r,original in zip(e['records'],canonical['records']):
                target=page.parent/r['analysis_href'].split('#')[0]
                detail=embedded(target,'workbenchData')
                self.assertEqual(detail['record']['measurements'],original['measurements'])
                self.assertEqual(detail['response']['samples'],[{k:s[k] for k in ('frequency_Hz','gain_real','gain_imag','magnitude_V_per_V','magnitude_dB','phase_deg')} for s in original['ac_response']['samples']])
                self.assertEqual(detail['response']['cutoff']['upper_3dB_Hz'],original['ac_response']['cutoff']['upper_3dB_Hz'])

    def test_missing_bandwidth_is_preserved_with_its_availability(self):
        source=self.factory.fixture('phase2a',('missing','triode'),name='missing_bw')
        _,data=self.build(sources=[source])
        r=data['experiments'][0]['records'][0]
        self.assertIsNone(r['measurements']['bandwidth_Hz']['value'])
        self.assertEqual(r['engineering']['bandwidth_status'],'not_found_within_sweep')
        self.assertIsNone(r['optimisation']['feasibility'])

    def test_selected_scan_links_preserve_experiment_and_point(self):
        page,data=self.build()
        for e in data['experiments']:
            eid=e['experiment']['experiment_id']
            for r in e['records']:
                target=page.parent/r['analysis_href'].split('#')[0];html=target.read_text(encoding='utf-8')
                self.assertIn('id="homeNav" href="../../../index.html#home"',html)
                self.assertIn('href="../../../index.html#explore/'+eid+'/'+r['identity']['record_id']+'"',html)
                self.assertIn('id="gridResultsNav" href="../../../grid/index.html"',html)

    def test_grid_is_built_by_existing_exporter_and_links_back_to_catalogue(self):
        page,data=self.build()
        child=page.parent/data['grid']['href']
        grid=embedded(child,'gridData')
        self.assertEqual(len(grid['records']),4)
        self.assertEqual(grid['experiment']['saved_front_ids'],['candidate_000'])
        self.assertIn('id="experimentCatalogueNav" href="../index.html#home"',child.read_text(encoding='utf-8'))
        self.assertEqual(len(list(page.parent.rglob('*.html'))),10)

    def test_no_grid_build_has_no_false_grid_links(self):
        page,data=self.build(include_grid=False)
        self.assertIsNone(data['grid'])
        self.assertFalse((page.parent/'grid').exists())
        for e in data['experiments']:
            for r in e['records']:
                self.assertNotIn('id="gridResultsNav"',(page.parent/r['analysis_href'].split('#')[0]).read_text(encoding='utf-8'))

    def test_local_evidence_resolves_to_original_experiment_files(self):
        page,data=self.build()
        for source,e in zip([self.source,self.other],data['experiments']):
            for artifact in e['evidence']:
                if artifact['href']:
                    self.assertEqual((page.parent/unquote(artifact['href'])).resolve(),source/artifact['artifact_id'])
            for r in e['records']:
                target=page.parent/r['analysis_href'].split('#')[0]
                for artifact in embedded(target,'workbenchData')['evidence']:
                    if artifact['href']:
                        self.assertEqual((target.parent/unquote(artifact['href'])).resolve(),source/artifact['artifact_id'])

    def test_missing_raw_has_no_link_but_does_not_erase_saved_measurements(self):
        (self.source/'rd_000/ac/circuit.raw').unlink()
        page,data=self.build()
        detail=embedded(page.parent/data['experiments'][0]['records'][0]['analysis_href'].split('#')[0],'workbenchData')
        raw=next(a for a in detail['evidence'] if a['artifact_id']=='rd_000/ac/circuit.raw')
        self.assertIsNone(raw['href'])
        self.assertEqual(detail['record']['measurements']['gain_magnitude_V_per_V']['value'],2.)

    def test_export_neither_mutates_history_nor_canonical_nor_recalculates_pareto(self):
        before={p:p.read_bytes() for root in (self.source,self.other,self.grid) for p in root.rglob('*') if p.is_file()}
        canonical=load_experiment(self.source,workspace=self.workspace);original=copy.deepcopy(canonical)
        with patch('optimization.pareto_front',side_effect=AssertionError('No reranking')):
            exploration.scan_overview(canonical,self.source,self.workspace/'outputs/projected')
            self.build()
        self.assertEqual(canonical,original)
        self.assertTrue(all(p.read_bytes()==value for p,value in before.items()))

    def test_execution_conflict_is_rejected_before_export(self):
        self.factory.write(self.source/'rd_000/ac/execution.json',{'process_started':False,'return_code':1})
        with self.assertRaises(ContractError):self.build()
        self.assertFalse((self.workspace/'outputs/view').exists())

    def test_unknown_sweep_metadata_is_not_guessed_from_folder_name(self):
        summary=self.factory.read(self.source/'summary.json');summary['rows'][0]['sweep_variable']='UNKNOWN'
        self.factory.write(self.source/'summary.json',summary)
        with self.assertRaises(ValueError):self.build()
        self.assertFalse((self.workspace/'outputs/view').exists())

    def test_duplicate_sources_and_non_scan_sources_are_refused(self):
        with self.assertRaises(ValueError):self.build(sources=[self.source,self.source])
        with self.assertRaises(ValueError):self.build(sources=[self.grid])
        self.assertFalse((self.workspace/'outputs/view').exists())

    def test_output_is_new_and_source_overlap_or_outside_paths_are_refused(self):
        page,_=self.build();original=page.read_bytes()
        for target in (page.parent,self.source/'nested',self.workspace/'outside',self.workspace/'outputs'):
            with self.assertRaises(ValueError):
                exploration.build(target,[self.source],self.grid,workspace=self.workspace)
        self.assertEqual(page.read_bytes(),original)

    def test_projection_contains_no_private_paths_or_arbitrary_execution_metadata(self):
        _,data=self.build();text=json.dumps(data)
        self.assertNotIn(str(self.workspace),text)
        self.assertNotRegex(text,r'[A-Za-z]:[\\/]|file://|LOCALAPPDATA|USERNAME')

    def test_new_home_navigation_plots_and_template_protection(self):
        page,_=self.build();html=page.read_text(encoding='utf-8')
        for name in ('experimentCards','experimentSelect','sweepSelect','pointSelect','scanGainPlot','scanBandwidthPlot','scanPowerPlot','scanTable','openPointAnalysis','scanComparison'):
            self.assertIn('id="'+name+'"',html)
        self.assertIn('Random 多候选集成：PENDING',html)
        self.assertNotRegex(html,r'<script[^>]+src=|<link[^>]+href="https?://')
        self.assertNotIn('SOURCE TEMPLATE',html)
        template=(exploration.ROOT/'ui/exploration_workbench.template.html').read_text(encoding='utf-8')
        self.assertIn('SOURCE TEMPLATE',template)
        self.assertIn("if(document.documentElement.dataset.explorationBuild==='ready')",template)

    def test_cli_rejects_conflicting_options_without_writing(self):
        with self.assertRaises(SystemExit) as result:
            exploration.main(['--no-grid','--grid',str(self.grid)])
        self.assertEqual(result.exception.code,2)
        self.assertFalse((self.workspace/'outputs').exists())


@unittest.skipUnless(shutil.which('node'),'Optional installed Node needed for production display helper probes')
class ExplorationDisplayTests(unittest.TestCase):
    def probe(self, expression):
        code='const ui=require('+json.dumps(str(exploration.ROOT/'ui/exploration_workbench.js'))+');process.stdout.write(JSON.stringify('+expression+'));'
        run=subprocess.run([shutil.which('node'),'-e',code],capture_output=True,text=True,encoding='utf-8',check=True,timeout=10)
        return json.loads(run.stdout)

    def test_missing_and_unavailable_values_are_not_zero(self):
        self.assertEqual(self.probe("[0,null,3].map((v,i)=>ui.value({measurements:{q:{value:v,availability:i===2?'unavailable':'available'}}},'q'))"),[0,None,None])

    def test_record_keys_are_scoped_to_experiment(self):
        self.assertEqual(self.probe("['scan_a','scan_b'].map(e=>ui.identity(e,'rd_000'))"),['scan_a/rd_000','scan_b/rd_000'])

    def test_sweep_sort_is_display_only_and_does_not_mutate_saved_order(self):
        result=self.probe("(()=>{const r=(id,x,v)=>({id,sweep:{variable:v},parameters:{RD:{availability:'available',value:x}}});const a=[r('b',8,'RD'),r('a',2,'RD'),r('c',1,'VBIAS')];return [ui.sweep(a,'RD').map(r=>r.id),a.map(r=>r.id)];})()")
        self.assertEqual(result,[['a','b'],['b','a','c']])

    def test_missing_measurements_and_rejected_points_break_valid_curve(self):
        result=self.probe("(()=>{const a=[['a',1,'valid'],['b',null,'valid'],['c',2,'valid'],['d',3,'invalid_region'],['e',4,'valid']].map(([id,y,s],i)=>({id,parameters:{RD:{value:i+1,availability:'available'}},measurements:{q:{value:y,availability:y===null?'unavailable':'available'}},engineering:{source_status:s}}));return [ui.points(a,'RD','q').map(r=>r.id),ui.segments(a,'RD','q').map(a=>a.map(r=>r.id))];})()")
        self.assertEqual(result,[['a','c','d','e'],[['a'],['c'],['e']]])

    def test_nonrecorded_evidence_kind_is_not_called_synthetic(self):
        result=self.probe("['ltspice','synthetic_fixture','not_recorded'].map(ui.evidenceKindLabel)")
        self.assertIn('LTspice',result[0]);self.assertIn('SYNTHETIC',result[1]);self.assertIn('not recorded',result[2]);self.assertNotIn('SYNTHETIC',result[2])




    def test_evidence_packaging_labels_and_links_keep_source_missing_distinct(self):
        # Synthetic evidence states exercise production JS; no original files are opened.
        expression = "(()=>{const cases=[{packaging_status:'Not Packaged',access_status:'available',href:'must-not-open.cir'},{packaging_status:'Source Missing',access_status:'missing',href:'must-not-open.cir'},{packaging_status:'Unknown',access_status:'available',href:'must-not-open.cir'},{packaging_status:'Packaged',access_status:'available',href:'netlist.cir'},{packaging_status:'Packaged',access_status:'available',href:null},{access_status:'available',href:'original.cir'},{access_status:'missing',href:null},{packaging_status:'unexpected',access_status:'available',href:'must-not-open.cir'},{access_status:'available',href:null}];return cases.map(ui.evidencePresentation);})()"
        code='const ui=require('+json.dumps(str(exploration.ROOT/'ui/exploration_workbench.js'))+');process.stdout.write(JSON.stringify('+expression+'));'
        run=subprocess.run([shutil.which('node'),'-e',code],capture_output=True,text=True,encoding='utf-8',check=True,timeout=10)
        self.assertEqual(json.loads(run.stdout), [{'label': 'Not Packaged / 未打包', 'href': None}, {'label': 'Source Missing / 源缺失', 'href': None}, {'label': 'Unknown / 未知', 'href': None}, {'label': 'Packaged / 已打包', 'href': 'netlist.cir'}, {'label': 'Packaged / 已打包', 'href': None}, {'label': 'Available / 可用', 'href': 'original.cir'}, {'label': 'Source Missing / 源缺失', 'href': None}, {'label': 'Unknown / 未知', 'href': None}, {'label': 'Available / 可用', 'href': None}])


class ExplicitScanInputTests(unittest.TestCase):
    def test_missing_scans_and_missing_linked_grid_fail_before_loading(self):
        with tempfile.TemporaryDirectory(prefix="explicit_scan_synthetic_") as t:
            root = Path(t)
            with patch.object(exploration, "load_experiment", side_effect=AssertionError("No history discovery")):
                with self.assertRaisesRegex(ValueError, "explicit"):
                    exploration.build(root/"outputs/a", workspace=root)
                with self.assertRaisesRegex(ValueError, "explicit Grid"):
                    exploration.build(root/"outputs/b", [root/"scan"], workspace=root)
            self.assertFalse((root/"outputs").exists())

if __name__=='__main__':unittest.main()

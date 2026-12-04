"""Permanent offline WP4-B tests. Generated fixtures are synthetic, not LTspice data."""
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
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import build_random_workbench as random
import build_analysis_workbench as analysis
import build_grid_workbench as grid
from workbench_adapter import load_experiment
from workbench_schema import ContractError
import test_workbench_adapter as fixtures

def embedded(page,name='gridData'):
 return json.loads(re.search('<script id="'+name+'"[^>]*>(.*?)</script>',page.read_text(encoding='utf8'),re.S)[1])

class RandomWorkbenchTests(unittest.TestCase):
 def setUp(self):
  temp=tempfile.TemporaryDirectory(prefix='wp4b_synthetic_');self.addCleanup(temp.cleanup)
  self.root=Path(temp.name);self.factory=fixtures.AdapterTests();self.factory.root=self.root
  self.sources=[self.factory.fixture('random',('valid','missing','triode','cutoff'),name='synthetic_seed0'),self.factory.fixture('random',('triode','budget'),name='synthetic_seed2',seed=2,completed=False)]
  guard=patch('subprocess.Popen',side_effect=AssertionError('Export cannot launch processes'));guard.start();self.addCleanup(guard.stop)
  rank=patch('optimization.pareto_front',side_effect=AssertionError('No reranking'));rank.start();self.addCleanup(rank.stop)
 def build(self,name='view',sources=None):
  return random.build(self.root/'outputs'/name,self.sources if sources is None else sources,include_context=False,workspace=self.root)
 def test_two_runs_keep_separate_ids_seed_and_front(self):
  page,runs=self.build()
  self.assertEqual([r['experiment']['seed'] for r in runs],[0,2])
  self.assertEqual([len(r['records']) for r in runs],[4,2])
  self.assertNotEqual(runs[0]['records'][0]['identity'],runs[1]['records'][0]['identity'])
  self.assertTrue(all(r['optimisation']['pareto']['membership'] is None for r in runs[1]['records']))
  for run in runs:
   self.assertIn('random/'+run['experiment']['experiment_id']+'/index.html#random',page.read_text(encoding='utf8'))
 def test_every_saved_value_mask_parameter_and_status_is_unchanged(self):
  page,runs=self.build()
  for source,run in zip(self.sources,runs):
   canonical=load_experiment(source,workspace=self.root)
   for row,original in zip(run['records'],canonical['records']):
    self.assertEqual(row['optimisation'],original['optimisation'])
    self.assertEqual(row['identity'],original['identity'])
    for key in grid.METRICS:self.assertEqual(row['measurements'][key],original['measurements'][key])
    for key,value in row['engineering'].items():self.assertEqual(value,original['engineering'][key])
 def test_details_preserve_samples_and_return_exact_run_candidate(self):
  page,runs=self.build()
  for source,run in zip(self.sources,runs):
   canonical=load_experiment(source,workspace=self.root)
   base=page.parent/'random'/run['experiment']['experiment_id']
   self.assertEqual(embedded(base/'index.html'),run)
   for row,original in zip(run['records'],canonical['records']):
    if not row['analysis_href']:continue
    target=base/row['analysis_href'].split('#')[0];html=target.read_text(encoding='utf8');detail=embedded(target,'workbenchData')
    self.assertEqual(detail['record']['measurements'],original['measurements'])
    self.assertEqual(detail['record']['optimisation'],original['optimisation'])
    self.assertIn('../../index.html#random/'+row['identity']['record_id'],html)
    self.assertEqual(detail['experiment']['experiment_id'],run['experiment']['experiment_id'])
    expected=analysis.presentation(canonical,row['identity']['record_id'],source,target.parent)
    expected['record']['optimisation']=copy.deepcopy(original['optimisation'])
    expected['record']['engineering']['exclusion_reasons']=copy.deepcopy(original['engineering']['exclusion_reasons'])
    self.assertEqual(detail,expected)
    for artifact in detail['evidence']:
     if artifact['href']:self.assertEqual((target.parent/unquote(artifact['href'])).resolve(),source/artifact['artifact_id'])
 def test_budget_exhausted_has_no_fabricated_analysis_or_measurement(self):
  page,runs=self.build();row=runs[1]['records'][1]
  self.assertIsNone(row['analysis_href']);self.assertIsNone(row['measurements']['power_W']['value'])
  self.assertFalse((page.parent/'random/synthetic_seed2/candidates/candidate_001').exists())
 def test_missing_and_real_zero_are_distinct(self):
  _,runs=self.build();missing=runs[0]['records'][1];zero=runs[0]['records'][3]
  self.assertIsNone(missing['measurements']['bandwidth_Hz']['value'])
  self.assertFalse(missing['optimisation']['source_observation']['mask']['bandwidth_Hz'])
  self.assertEqual(zero['measurements']['power_W']['value'],0)
  self.assertTrue(zero['optimisation']['source_observation']['mask']['power_W'])
 def test_source_and_canonical_immutable(self):
  before={str(p):p.read_bytes() for s in self.sources for p in s.rglob('*') if p.is_file()}
  canonical=load_experiment(self.sources[0],workspace=self.root);old=copy.deepcopy(canonical)
  random.overview(canonical,self.sources[0],self.root/'outputs/unused');self.assertEqual(canonical,old)
  self.build();self.assertEqual(before,{p:Path(p).read_bytes() for p in before})
 def test_output_reuse_overlap_and_duplicate_sources_refused(self):
  page,_=self.build();old=page.read_bytes()
  with self.assertRaises(ValueError):self.build()
  self.assertEqual(old,page.read_bytes())
  with self.assertRaises(ValueError):self.build('dup',[self.sources[0]]*2)
  with self.assertRaises(ValueError):random.build(self.sources[0]/'nested',self.sources,workspace=self.root)
 def test_grid_is_not_relabelled_random(self):
  source=self.factory.fixture('grid',name='synthetic_grid')
  with self.assertRaisesRegex(ValueError,'Random'):self.build('wrong',[source])
  self.assertFalse((self.root/'outputs/wrong').exists())
 def test_inconsistent_saved_mask_refused_before_output(self):
  p=self.sources[0]/'evaluations.json';data=json.loads(p.read_text());data['records'][0]['observation']['mask']['power_W']=False;self.factory.write(p,data)
  with self.assertRaises(ContractError):self.build()
  self.assertFalse((self.root/'outputs/view').exists())
 def test_saved_front_not_recomputed(self):
  source=self.factory.fixture('random',('valid','valid'),name='saved_subset')
  # Use the fixture's authoritative saved set unchanged; patched ranker above
  # ensures neither exporting nor validation invokes a Pareto calculation.
  _,runs=self.build('front',[source]);self.assertEqual(runs[0]['experiment']['saved_front_ids'],load_experiment(source,workspace=self.root)['experiments'][0]['saved_front_ids'])
 def test_new_navigation_slot_changes_fail_explicitly(self):
  with self.assertRaises(ValueError):random.replace_once('changed','expected','new')
 def test_template_is_offline_and_has_status_and_unknown_filters(self):
  page,runs=self.build();target=page.parent/'random/synthetic_seed0/index.html';html=target.read_text(encoding='utf8')
  self.assertNotRegex(html,r'<script[^>]+src=|<link[^>]+href="https?://')
  self.assertNotIn('__GRID_APP__',html);self.assertNotIn('grid-template-warning',html)
  for text in ('Source status','value="unknown"','status:budget_exhausted','Performance','Saved observation mask:'):self.assertIn(text,html)

class HistoricalRandomTests(unittest.TestCase):
 @unittest.skipUnless(all((random.ROOT/'outputs'/n).is_dir() for n in random.DEFAULT_RANDOMS),'Private historical runs not bundled')
 def test_actual_two_runs_preserve_four_records_and_three_analysis_pages(self):
  observations=[]
  for name in random.DEFAULT_RANDOMS:
   source=random.ROOT/'outputs'/name
   canonical=load_experiment(source)
   with patch('optimization.pareto_front',side_effect=AssertionError('No reranking')):
    projected=random.overview(canonical,source,random.ROOT/'outputs/unused_test_destination')
   self.assertEqual(len(projected['records']),2)
   for row,record in zip(projected['records'],canonical['records']):
    self.assertEqual(row['optimisation'],record['optimisation'])
    for key in grid.METRICS:self.assertEqual(row['measurements'][key],record['measurements'][key])
   observations.append(projected)
  self.assertEqual(sum(bool(row['analysis_href']) for run in observations for row in run['records']),3)
  self.assertEqual(observations[0]['experiment']['saved_front_ids'],['candidate_001'])
  self.assertEqual([row['optimisation']['pareto']['membership'] for row in observations[1]['records']],[None,None])
 @unittest.skipUnless((random.ROOT/'outputs'/analysis.DEFAULT_EXPERIMENT).is_dir(),'Private historical run not bundled')
 def test_old_random_single_candidate_projection_byte_identical(self):
  source=random.ROOT/'outputs'/analysis.DEFAULT_EXPERIMENT
  data=analysis.presentation(load_experiment(source),'candidate_001',source,random.ROOT/'outputs/unused_test_destination')
  self.assertEqual(hashlib.sha256(grid.encoded(data).encode()).hexdigest(),'ecebf0cf5a69b1697719f012a311b68b9b515f669eaf22143c7f7e88c3d258ac')

@unittest.skipUnless(shutil.which('node'),'Optional existing Node')
class RandomDisplayTests(unittest.TestCase):
 def test_saved_status_and_unknown_filters_and_plot_zero_null(self):
  js='const ui=require('+json.dumps(str(random.ROOT/'ui/random_workbench.js'))+');const r={engineering:{source_status:"budget_exhausted"},optimisation:{feasibility:false,pareto:{membership:null}},measurements:{x:{availability:"available",value:0},y:{availability:"unavailable",value:null}}};process.stdout.write(JSON.stringify([ui.matches(r,"status:budget_exhausted"),ui.matches(r,"unknown"),ui.matches(r,"pareto"),ui.value(r,"x"),ui.value(r,"y"),ui.plotRecords([r],"x","y").length]));'
  run=subprocess.run([shutil.which('node'),'-e',js],capture_output=True,text=True,check=True,timeout=10)
  self.assertEqual(json.loads(run.stdout),[True,True,False,0,None,0])



 def test_evidence_packaging_labels_and_links_keep_source_missing_distinct(self):
     # Synthetic evidence states exercise production JS; no original files are opened.
     expression = "(()=>{const cases=[{packaging_status:'Not Packaged',access_status:'available',href:'must-not-open.cir'},{packaging_status:'Source Missing',access_status:'missing',href:'must-not-open.cir'},{packaging_status:'Unknown',access_status:'available',href:'must-not-open.cir'},{packaging_status:'Packaged',access_status:'available',href:'netlist.cir'},{packaging_status:'Packaged',access_status:'available',href:null},{access_status:'available',href:'original.cir'},{access_status:'missing',href:null},{packaging_status:'unexpected',access_status:'available',href:'must-not-open.cir'},{access_status:'available',href:null}];return cases.map(ui.evidencePresentation);})()"
     code='const ui=require('+json.dumps(str(random.ROOT/'ui/random_workbench.js'))+');process.stdout.write(JSON.stringify('+expression+'));'
     run=subprocess.run([shutil.which('node'),'-e',code],capture_output=True,text=True,encoding='utf-8',check=True,timeout=10)
     self.assertEqual(json.loads(run.stdout), [{'label': 'Not Packaged / 未打包', 'href': None}, {'label': 'Source Missing / 源缺失', 'href': None}, {'label': 'Unknown / 未知', 'href': None}, {'label': 'Packaged / 已打包', 'href': 'netlist.cir'}, {'label': 'Packaged / 已打包', 'href': None}, {'label': 'Available / 可用', 'href': 'original.cir'}, {'label': 'Source Missing / 源缺失', 'href': None}, {'label': 'Unknown / 未知', 'href': None}, {'label': 'Available / 可用', 'href': None}])


class ExplicitRandomContextTests(unittest.TestCase):
    def test_missing_inputs_never_discover_private_context(self):
        with tempfile.TemporaryDirectory(prefix="explicit_random_synthetic_") as t:
            root = Path(t)
            with patch.object(random, "load_experiment", side_effect=AssertionError("No history discovery")):
                with self.assertRaisesRegex(ValueError, "explicit"):
                    random.build(root/"outputs/a", workspace=root)
                with self.assertRaisesRegex(ValueError, "explicit"):
                    random.build(root/"outputs/b", [root/"run"], workspace=root)
            self.assertFalse((root/"outputs").exists())

    def test_explicit_synthetic_random_scan_grid_catalogue_remains_connected(self):
        with tempfile.TemporaryDirectory(prefix="connected_context_synthetic_") as t:
            root = Path(t)
            factory = fixtures.AdapterTests(); factory.root = root
            rr = factory.fixture("random", ("valid",), name="synthetic_random")
            ss = factory.fixture("phase2a", ("valid", "triode"), name="synthetic_scan")
            gg = factory.fixture("grid", ("valid", "missing"), name="synthetic_grid")
            with patch("subprocess.Popen", side_effect=AssertionError("No simulator")), patch("optimization.pareto_front", side_effect=AssertionError("No reranking")):
                page, runs = random.build(root/"outputs/context", [rr],
                    scan_experiments=[ss], grid_experiment=gg, workspace=root)
            text = page.read_text("utf-8")
            self.assertIn("random/synthetic_random/index.html#random", text)
            self.assertTrue((page.parent/"grid/index.html").is_file())
            self.assertIn("synthetic_scan", text)
            self.assertEqual(runs[0]["experiment"]["experiment_id"], "synthetic_random")

if __name__=='__main__':unittest.main()

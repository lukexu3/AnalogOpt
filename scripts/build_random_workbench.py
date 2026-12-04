"""Export saved Random runs into a new offline scan/Grid/Random catalogue.
No simulation, candidate evaluation, RAW extraction or historical reranking.
"""
import argparse
import copy
import html
import json
from pathlib import Path
import uuid
from build_analysis_workbench import ROOT, _inside, presentation, render_template
from workbench_adapter import load_experiment
from workbench_schema import ContractError, validate_dataset
import build_grid_workbench as grid
import build_exploration_workbench as scans
from build_grid_workbench import METRICS, STAGE_FIELDS

DEFAULT_RANDOMS = ('part3b_random_live_seed0_20261023T181150Z_8b5cda1a',
                   'part3b_random_live_seed2_20261023T181150Z_8b5cda1a')

def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('Accepted renderer navigation slot changed')
    return text.replace(old, new)

def overview(data, source, destination):
    """Copy validated fields. Membership is copied, never recomputed."""
    validate_dataset(data)
    if len(data["experiments"]) != 1 or data["experiments"][0]["source_format"] != "random":
        raise ValueError("Select exactly one saved Random experiment")
    experiment = data["experiments"][0]
    rows = []
    for record in data["records"]:
        rid = record["identity"]["record_id"]
        detail_available = record["circuit"]["recorded_netlist"] is not None
        rows.append({"identity": copy.deepcopy(record["identity"]),
                     "parameters": {k: copy.deepcopy(record["circuit"]["inputs"][k]) for k in ("RD", "VBIAS")},
                     "measurements": {k: copy.deepcopy(record["measurements"][k]) for k in METRICS},
                     "engineering": {k: copy.deepcopy(record["engineering"][k]) for k in (
                         "source_status", "region", "bandwidth_status", "dc_validity", "ac_validity", "display_usage", "exclusion_reasons")},
                     "analyses": {k: {f: stage[f] for f in STAGE_FIELDS} for k, stage in record["analyses"].items()},
                     "optimisation": copy.deepcopy(record["optimisation"]),
                     "analysis_href": "candidates/" + rid + "/index.html#analysis" if detail_available else None})
    # Reuse original shared artifact targets already projected by the analysis builder.
    first = next((r for r in data["records"] if r["circuit"]["recorded_netlist"] is not None), None)
    references = []
    if first is not None:
        projected = presentation(data, first["identity"]["record_id"], source, destination)
        references = [a for a in projected["evidence"] if "/" not in a["artifact_id"]]
    return {"view_kind": "saved_random_results", "canonical_schema": data["schema"],
            "experiment": {k: copy.deepcopy(experiment[k]) for k in (
                "experiment_id", "seed", "source_format", "evidence_kind", "identity_completeness", "evaluation_completed",
                "execution_success", "budget", "front_completeness", "saved_front_ids", "authority_confirmed",
                "authority_refs", "authority_scope", "source_provisional")},
            "objective_directions": {"gain_magnitude_V_per_V": "maximize", "bandwidth_Hz": "maximize", "power_W": "minimize"},
            "records": rows, "evidence": references}


def detail_html(canonical, rid, source, directory, context):
    page = grid.detail_html(canonical, rid, source, directory)
    original = presentation(canonical, rid, source, directory)
    projected = copy.deepcopy(original)
    record = next(r for r in canonical['records'] if r['identity']['record_id'] == rid)
    projected['record']['optimisation'] = copy.deepcopy(record['optimisation'])
    projected['record']['engineering']['exclusion_reasons'] = copy.deepcopy(record['engineering']['exclusion_reasons'])
    page = replace_once(page, grid.encoded(original), grid.encoded(projected))
    mask = html.escape(json.dumps(record['optimisation']['source_observation']['mask']))
    page = replace_once(page, '<div id="performanceCards"', '<p id="randomObservationMask">Saved Random observation mask / 保存目标掩码: '+mask+'</p><div id="performanceCards"')
    page = replace_once(page, '<a id="gridResultsNav" href="../../index.html#grid/' + rid + '">04 Grid Results / 网格结果</a>', '')
    page = replace_once(page, '<button disabled aria-disabled="true">05 Random Comparison <small>Not integrated / 未集成</small></button>',
                        '<a id="randomResultsNav" href="../../index.html#random/' + rid + '">05 Random Results / 随机结果</a>')
    if context:
        page = replace_once(page, '<button disabled aria-disabled="true">03 Phase 2A Sweeps <small>Not integrated / 未集成</small></button>',
                            '<a href="../../../../index.html#home">03 Experiments / 实验总览</a><a href="../../../../grid/index.html#grid">04 Grid Results / 网格结果</a>')
    return page

def render_run(canonical, source, directory, context):
    data = overview(canonical, source, directory)
    if not data['records']:
        raise ValueError('Random run has no saved submissions')
    pages = {}
    for row in data['records']:
        if row['analysis_href']:
            relative = Path(row['analysis_href'].split('#')[0])
            pages[relative] = detail_html(canonical, row['identity']['record_id'], source, directory / relative.parent, context)
    template = (ROOT/'ui/random_workbench.template.html').read_text(encoding='utf8')
    pages[Path('index.html')] = render_template(template, {
        '__GRID_BUILD_STATE__': 'ready', '__DATA__': grid.encoded(data),
        '__STYLES__': (ROOT/'ui/styles.css').read_text(encoding='utf8'),
        '__ANALYSIS_STYLES__': (ROOT/'ui/analysis_workbench.css').read_text(encoding='utf8'),
        '__GRID_STYLES__': (ROOT/'ui/grid_workbench.css').read_text(encoding='utf8'),
        '__GRID_APP__': (ROOT/'ui/random_workbench.js').read_text(encoding='utf8')})
    return pages, data

def build(output=None, experiments=None, *, include_context=True, scan_experiments=None, grid_experiment=None, workspace=ROOT):
    workspace = Path(workspace).resolve()
    if experiments is None:
        raise ValueError("Provide explicit saved Random runs")
    if include_context and (not scan_experiments or grid_experiment is None):
        raise ValueError("Linked Scan/Grid require explicit inputs; no historical defaults")
    if not include_context and (scan_experiments is not None or grid_experiment is not None):
        raise ValueError("Random-only cannot silently ignore Scan/Grid inputs")
    sources = [_inside(p,workspace) for p in experiments]
    if not sources or len(set(sources)) != len(sources):
        raise ValueError('Select unique saved Random runs')
    destination = _inside(output or workspace/'outputs'/('random_workbench_'+uuid.uuid4().hex),workspace/'outputs')
    if destination.exists() or destination == workspace/'outputs' or any(destination.is_relative_to(s) for s in sources):
        raise ValueError('Output must be new and outside source experiments')
    datasets = [load_experiment(s,workspace=workspace) for s in sources]
    ids = [d['experiments'][0]['experiment_id'] for d in datasets]
    if len(set(ids)) != len(ids):
        raise ValueError('Run identities must be distinct')
    pages, runs = {}, []
    for source, canonical, eid in zip(sources,datasets,ids):
        relative = Path('random')/eid
        rendered, data = render_run(canonical,source,destination/relative,include_context)
        pages.update({relative/p:h for p,h in rendered.items()})
        runs.append(data)
    cards = []
    for data,eid in zip(runs,ids):
        link = 'random/'+eid+'/index.html#random'
        exp = data['experiment']
        cards.append('<a class="experiment-card" href="'+html.escape(link,quote=True)+'"><h2>Random Search · Seed '+html.escape(str(exp['seed']))+'</h2><p>'+html.escape(eid)+'</p><p>'+str(len(data['records']))+' saved submissions · completed='+str(exp['evaluation_completed'])+' · front='+html.escape(exp['front_completeness'])+'</p></a>')
    links = '<section id="randomRuns"><h2>Saved Random Search / 随机搜索运行</h2><div class="experiment-cards">'+''.join(cards)+'</div><p>Each run retains its own saved front. No cross-run ranking / 各运行前沿独立，不跨实验排名。</p></section>'
    if include_context:
        # Existing builders create new children only; accepted exports stay untouched.
        page,_ = scans.build(destination,scan_experiments,grid_experiment,workspace=workspace)
        catalogue = page.read_text(encoding='utf8')
        catalogue = replace_once(catalogue, '<div id="experimentCards" class="experiment-cards"></div>', '<div id="experimentCards" class="experiment-cards"></div>'+links)
        catalogue = replace_once(catalogue, 'Random multi-candidate integration / Random 多候选集成：PENDING / 尚未实现。', 'Random saved multi-candidate integration / Random 已保存多候选集成：WP4-B。')
        pages[Path('index.html')] = catalogue
    else:
        pages[Path('index.html')] = '<!doctype html><html lang="en"><meta charset="utf-8"><title>Saved Random runs</title><h1>AnalogOpt Workbench</h1>'+links+'</html>'
        destination.mkdir(parents=True,exist_ok=False)
    for relative,page in pages.items():
        target = destination/relative
        target.parent.mkdir(parents=True,exist_ok=True)
        if relative == Path('index.html') and include_context:
            target.write_text(page,encoding='utf8')
        else:
            with target.open('x',encoding='utf8') as handle: handle.write(page)
    return destination/'index.html', runs

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--randoms',type=Path,nargs='+',required=True)
    parser.add_argument('--scans',type=Path,nargs='+',help='Explicit Scan inputs for linked catalogue')
    parser.add_argument('--grid',type=Path,help='Explicit Grid input for linked catalogue')
    parser.add_argument('--random-only',action='store_true',help='Omit scan/Grid children')
    parser.add_argument('--output',type=Path)
    args=parser.parse_args(argv)
    if args.random_only and (args.scans is not None or args.grid is not None):
        parser.error("--random-only cannot be combined with --scans or --grid")
    if not args.random_only and (not args.scans or args.grid is None):
        parser.error("Linked catalogue requires --scans and --grid, or explicit --random-only")
    try:
        page,runs=build(args.output,args.randoms,include_context=not args.random_only,
                        scan_experiments=args.scans,grid_experiment=args.grid)
    except (OSError,ValueError) as error:
        print('Random Workbench not generated: '+(str(error) if isinstance(error,ContractError) else type(error).__name__))
        return 1
    print('Open in a browser: '+page.as_uri())
    print('Saved Random submissions: '+str(sum(len(r['records']) for r in runs)))
    print('No simulation, evaluation or Pareto recomputation.')
    return 0

if __name__=='__main__': raise SystemExit(main())

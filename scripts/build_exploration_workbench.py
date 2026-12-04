"""Export saved Phase 2A sweeps plus a linked, reused Grid Workbench.

WP1 owns engineering data. Only the original sweep-variable metadata is read
additionally; no simulation, measurement extraction or historical ranking.
"""
import argparse
import copy
import json
from pathlib import Path
import uuid

from build_analysis_workbench import ROOT, _inside, presentation, render_template
import build_grid_workbench as grid
from workbench_adapter import load_experiment
from workbench_schema import ContractError, validate_dataset

DEFAULT_SCANS = ("phase2a_20261015T182327Z_fq2_t5uj", "phase2a_20261015T182352Z_40wol0wx")


def scan_overview(canonical, source, destination):
    validate_dataset(canonical)
    if len(canonical["experiments"]) != 1 or canonical["experiments"][0]["source_format"] != "phase2a":
        raise ValueError("Parameter Exploration requires one saved Phase 2A experiment")
    source = Path(source).resolve()
    # WP1 has already strictly validated this summary. Its sweep_variable is
    # presentation metadata absent from the canonical record; never infer it
    # merely from the point directory name.
    rows = json.loads((source / "summary.json").read_text(encoding="utf-8-sig"))["rows"]
    metadata = {}
    for index, row in enumerate(rows):
        path = (source / row["result_directory"]).resolve()
        if not path.is_relative_to(source):
            raise ValueError("Sweep identity escapes the source experiment")
        rid = path.relative_to(source).as_posix()
        variable = row.get("sweep_variable")
        if rid in metadata or variable not in ("RD", "VBIAS"):
            raise ValueError("Missing, duplicate or unsupported saved sweep metadata")
        metadata[rid] = (variable, index, row)
    records = []
    for record in canonical["records"]:
        rid = record["identity"]["record_id"]
        if rid not in metadata:
            raise ValueError("Canonical point has no saved sweep metadata")
        variable, index, row = metadata[rid]
        inputs = record["circuit"]["inputs"]
        if row["RD_ohm"] != inputs["RD"]["value"] or row["VBIAS_V"] != inputs["VBIAS"]["value"]:
            raise ValueError("Sweep metadata parameters disagree with WP1")
        records.append({"identity": copy.deepcopy(record["identity"]),
                        "sweep": {"variable": variable, "source_ref": {"artifact_id": "summary.json", "pointer": "/rows/" + str(index) + "/sweep_variable"}},
                        "parameters": {k: copy.deepcopy(inputs[k]) for k in ("RD", "VBIAS")},
                        "measurements": copy.deepcopy(record["measurements"]),
                        "engineering": copy.deepcopy(record["engineering"]),
                        "optimisation": copy.deepcopy(record["optimisation"]),
                        "analysis_href": "experiments/" + record["identity"]["experiment_id"] + "/" + rid + "/index.html#analysis"
                                         if record["circuit"]["recorded_netlist"] is not None else None})
    if len(records) != len(metadata) or not records:
        raise ValueError("Sweep metadata and canonical record universe disagree")
    first = canonical["records"][0]
    refs = []
    if first["circuit"]["recorded_netlist"] is not None:
        refs = [a for a in presentation(canonical, first["identity"]["record_id"], source, destination)["evidence"] if "/" not in a["artifact_id"]]
    experiment = canonical["experiments"][0]
    return {"experiment": {k: copy.deepcopy(experiment[k]) for k in ("experiment_id", "source_format", "evidence_kind", "evaluation_completed", "identity_completeness", "front_completeness")},
            "capacitances": {k: copy.deepcopy(first["circuit"]["inputs"][k]) for k in ("cgs", "cgd", "cdb")},
            "records": records, "evidence": refs}


def scan_detail(canonical, rid, source, directory):
    # Reuse the existing accepted analysis renderer and its source-safe links.
    html = grid.detail_html(canonical, rid, source, directory)
    eid = canonical["experiments"][0]["experiment_id"]
    html = html.replace('../../index.html#home', '../../../index.html#home')
    old = '<button disabled aria-disabled="true">03 Phase 2A Sweeps <small>Not integrated / 未集成</small></button>'
    if html.count(old) != 1:
        raise ValueError("Analysis template scan navigation slot changed")
    html = html.replace(old, '<a id="explorationResultsNav" href="../../../index.html#explore/' + eid + '/' + rid + '">03 Scan Results / 扫描结果</a>')
    html = html.replace('href="../../index.html#grid/' + rid + '"', 'href="../../../grid/index.html"')
    return html


def build(output=None, experiments=None, grid_experiment=None, *, include_grid=True, workspace=ROOT):
    workspace = Path(workspace).resolve()
    if experiments is None:
        raise ValueError("Provide explicit saved scan experiments")
    if include_grid and grid_experiment is None:
        raise ValueError("Provide an explicit Grid experiment, or deliberately select no-grid")
    sources = [_inside(p, workspace) for p in experiments]
    if not sources or len(set(sources)) != len(sources):
        raise ValueError("Select at least one unique saved scan experiment")
    destination = _inside(output or workspace / "outputs" / ("exploration_workbench_" + uuid.uuid4().hex), workspace / "outputs")
    grid_source = _inside(grid_experiment, workspace) if include_grid else None
    if destination == workspace / "outputs" or destination.exists() or any(destination.is_relative_to(p) for p in sources + ([grid_source] if grid_source else [])):
        raise ValueError("Output must be a new directory below outputs, outside source experiments")
    datasets = [load_experiment(source, workspace=workspace) for source in sources]
    ids = [data["experiments"][0]["experiment_id"] for data in datasets]
    if len(set(ids)) != len(ids):
        raise ValueError("Experiment identities must be distinct")
    grid_info = None
    if include_grid:
        saved_grid = load_experiment(grid_source, workspace=workspace)
        if saved_grid["experiments"][0]["source_format"] != "grid":
            raise ValueError("Linked optimisation experiment must be a saved Grid")
        grid_info = {"experiment_id": saved_grid["experiments"][0]["experiment_id"], "href": "grid/index.html", "records": len(saved_grid["records"])}
    projected = [scan_overview(data, source, destination) for data, source in zip(datasets, sources)]
    data = {"view_kind": "parameter_exploration", "experiments": projected, "grid": grid_info}
    pages = {}
    for canonical, source, experiment in zip(datasets, sources, projected):
        for record in experiment["records"]:
            if record["analysis_href"] is not None:
                relative = Path(record["analysis_href"].split("#")[0])
                html = scan_detail(canonical, record["identity"]["record_id"], source, destination / relative.parent)
                if not include_grid:
                    html = html.replace('<a id="gridResultsNav" href="../../../grid/index.html">04 Grid Results / 网格结果</a>', '')
                pages[relative] = html
    pages[Path("index.html")] = render_template((ROOT / "ui/exploration_workbench.template.html").read_text(encoding="utf-8"), {
        "__EXPLORATION_STATE__": "ready", "__DATA__": grid.encoded(data),
        "__STYLES__": (ROOT / "ui/styles.css").read_text(encoding="utf-8"),
        "__ANALYSIS_STYLES__": (ROOT / "ui/analysis_workbench.css").read_text(encoding="utf-8"),
        "__EXPLORATION_STYLES__": (ROOT / "ui/exploration_workbench.css").read_text(encoding="utf-8"),
        "__EXPLORATION_APP__": (ROOT / "ui/exploration_workbench.js").read_text(encoding="utf-8")})
    destination.mkdir(parents=True, exist_ok=False)
    for relative, html in pages.items():
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as handle:
            handle.write(html)
    if include_grid:
        page, _ = grid.build(destination / "grid", grid_source, workspace=workspace)
        html = page.read_text(encoding="utf-8")
        slot = '<nav><a id="gridHomeNav"'
        if html.count(slot) != 1:
            raise ValueError("Grid catalogue navigation slot changed")
        # Only this newly generated child page is connected to its parent hub.
        html = html.replace(slot, '<nav><a id="experimentCatalogueNav" href="../index.html#home">00 Experiments / 实验总览</a><a id="gridHomeNav"')
        page.write_text(html, encoding="utf-8")
    return destination / "index.html", data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scans", type=Path, nargs="+", required=True, help="Explicit saved Phase 2A experiment directories")
    parser.add_argument("--grid", type=Path, help="Existing saved Grid; reuses the Grid exporter")
    parser.add_argument("--no-grid", action="store_true", help="Export scans without the linked Grid module")
    parser.add_argument("--output", type=Path, help="New directory below outputs")
    args = parser.parse_args(argv)
    if args.no_grid and args.grid is not None:
        parser.error("--grid and --no-grid cannot be combined")
    if not args.no_grid and args.grid is None:
        parser.error("Linked Grid requires --grid; use --no-grid only when intentionally omitting it")
    try:
        page, data = build(args.output, args.scans, args.grid, include_grid=not args.no_grid)
    except (OSError, ValueError) as error:
        print("Exploration Workbench not generated: " + (str(error) if isinstance(error, ContractError) else type(error).__name__))
        return 1
    print("Open in a browser: " + page.as_uri())
    print("Saved scan records: " + str(sum(len(e["records"]) for e in data["experiments"])))
    print("No simulation or ranking was run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

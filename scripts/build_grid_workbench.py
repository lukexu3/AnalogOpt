"""Export saved Grid results and linked candidate analyses; never simulate or rank.

The WP1 adapter is the only experiment reader. This is a local presentation
projection, not a new experiment schema or public demo dataset.
"""

import argparse
import copy
import json
from pathlib import Path
import re
import uuid

from build_analysis_workbench import ROOT, _inside, presentation, render_template
from workbench_adapter import load_experiment
from workbench_schema import ContractError, validate_dataset


DEFAULT_EXPERIMENT = "phase2b_20261016T192835Z_tggxe_t6"
METRICS = ("gain_magnitude_V_per_V", "gain_real_V_per_V", "gain_dB", "gain_phase_deg", "bandwidth_Hz", "power_W")
STAGE_FIELDS = ("source_executed", "process_started", "completion_state", "return_code", "measurement_status")


def encoded(data):
    text = json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    if re.search(r"[A-Za-z]:[\\/]|file://", text, re.I):
        raise ValueError("Presentation contains unexpected absolute filesystem metadata")
    return text


def overview(data, source, destination):
    """Copy validated fields. Membership is copied, never recomputed."""
    validate_dataset(data)
    if len(data["experiments"]) != 1 or data["experiments"][0]["source_format"] != "grid":
        raise ValueError("Select exactly one saved Grid experiment")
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
    return {"view_kind": "saved_grid_results", "canonical_schema": data["schema"],
            "experiment": {k: copy.deepcopy(experiment[k]) for k in (
                "experiment_id", "source_format", "evidence_kind", "identity_completeness", "evaluation_completed",
                "execution_success", "front_completeness", "saved_front_ids", "authority_confirmed",
                "authority_refs", "authority_scope", "source_provisional")},
            "objective_directions": {"gain_magnitude_V_per_V": "maximize", "bandwidth_Hz": "maximize", "power_W": "minimize"},
            "records": rows, "evidence": references}


def detail_html(data, rid, source, directory):
    projected = presentation(data, rid, source, directory)
    html = render_template((ROOT / "ui/analysis_workbench.template.html").read_text(encoding="utf-8"), {
        "__BUILD_STATE__": "ready", "__DATA__": encoded(projected),
        "__STYLES__": (ROOT / "ui/styles.css").read_text(encoding="utf-8"),
        "__ANALYSIS_STYLES__": (ROOT / "ui/analysis_workbench.css").read_text(encoding="utf-8"),
        "__APP__": (ROOT / "ui/app.js").read_text(encoding="utf-8"),
        "__ANALYSIS_APP__": (ROOT / "ui/analysis_workbench.js").read_text(encoding="utf-8")})
    html = html.replace('id="homeNav" href="#home"', 'id="homeNav" href="../../index.html#home"')
    html = html.replace('class="analysis-brand" href="#home"', 'class="analysis-brand" href="../../index.html#home"')
    old = '<button disabled aria-disabled="true">04 Phase 2B Grid <small>Not integrated / 未集成</small></button>'
    if html.count(old) != 1:
        raise ValueError("Analysis template Grid return-navigation slot has changed")
    return html.replace(old, '<a id="gridResultsNav" href="../../index.html#grid/' + rid + '">04 Grid Results / 网格结果</a>')


def build(output=None, experiment=None, *, workspace=ROOT):
    workspace = Path(workspace).resolve()
    if experiment is None:
        raise ValueError("Provide an explicit saved Grid experiment")
    source = _inside(experiment, workspace)
    destination = _inside(output or workspace / "outputs" / ("grid_workbench_" + uuid.uuid4().hex), workspace / "outputs")
    if destination == workspace / "outputs" or destination.exists() or destination.is_relative_to(source):
        raise ValueError("Output must be a new directory below outputs, outside the source experiment")
    canonical = load_experiment(source, workspace=workspace)
    data = overview(canonical, source, destination)
    pages = {}
    for row in data["records"]:
        if row["analysis_href"] is not None:
            rid = row["identity"]["record_id"]
            relative = Path("candidates") / rid / "index.html"
            pages[relative] = detail_html(canonical, rid, source, destination / relative.parent)
    pages[Path("index.html")] = render_template((ROOT / "ui/grid_workbench.template.html").read_text(encoding="utf-8"), {
        "__GRID_BUILD_STATE__": "ready",
        "__DATA__": encoded(data),
        "__STYLES__": (ROOT / "ui/styles.css").read_text(encoding="utf-8"),
        "__ANALYSIS_STYLES__": (ROOT / "ui/analysis_workbench.css").read_text(encoding="utf-8"),
        "__GRID_STYLES__": (ROOT / "ui/grid_workbench.css").read_text(encoding="utf-8"),
        "__GRID_APP__": (ROOT / "ui/grid_workbench.js").read_text(encoding="utf-8")})
    # All validation/rendering finishes before writing. Existing directories are refused.
    destination.mkdir(parents=True, exist_ok=False)
    for relative, html in pages.items():
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as handle:
            handle.write(html)
    return destination / "index.html", data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", type=Path, required=True, help="One existing saved Grid experiment inside this workspace")
    parser.add_argument("--output", type=Path, help="New directory below outputs; existing directories are refused")
    args = parser.parse_args(argv)
    try:
        page, data = build(args.output, args.experiment)
    except (OSError, ValueError) as error:
        print("Grid Workbench not generated: " + (str(error) if isinstance(error, ContractError) else type(error).__name__))
        return 1
    print("Open in a browser: " + page.as_uri())
    print("Saved candidates: " + str(len(data["records"])))
    print("Read-only export: no SPICE, candidate evaluation or Pareto recomputation.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

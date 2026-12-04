"""Build a local Home -> one saved Random candidate view through the WP1 adapter.

No SPICE, candidate evaluation, ranking, public dataset export or source repair.
The embedded object is a minimal presentation projection, not a new WP1 schema.
"""

import argparse
import copy
import json
import os
from pathlib import Path
import re
from urllib.parse import quote
import uuid

from workbench_adapter import load_experiment
from workbench_schema import ContractError, validate_dataset


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EXPERIMENT = "part3b_random_live_seed0_20261023T181150Z_8b5cda1a"
DEFAULT_CANDIDATE = "candidate_001"


def render_template(template, replacements):
    """Remove source-only guidance before a single pass of build substitution."""
    start, end = "<!-- TEMPLATE_ONLY_START -->", "<!-- TEMPLATE_ONLY_END -->"
    if template.count(start) != template.count(end):
        raise ValueError("Unbalanced source-template protection blocks")
    template = re.sub(re.escape(start) + r".*?" + re.escape(end), "", template, flags=re.S)
    if start in template or end in template:
        raise ValueError("Invalid source-template protection block order")
    token = r"__[A-Z][A-Z_]*__"
    if set(re.findall(token, template)) - set(replacements):
        raise ValueError("Unrecognised build placeholder in source template")
    return re.sub(token, lambda match: replacements[match[0]], template)


def _inside(path, boundary):
    result = Path(path).resolve()
    if not result.is_relative_to(Path(boundary).resolve()):
        raise ValueError("Path is outside the authorised workspace")
    return result


def presentation(data, candidate, experiment_directory, output_directory):
    """Project one validated record; deliberately withhold arbitrary source metadata."""
    validate_dataset(data)
    if len(data["experiments"]) != 1:
        raise ValueError("Select exactly one source experiment")
    experiment = data["experiments"][0]
    if experiment["source_format"] not in ("random", "grid", "phase2a"):
        raise ValueError("Candidate Analysis supports saved Random, Grid or Phase 2A records only")
    selected = [r for r in data["records"] if r["identity"]["record_id"] == candidate]
    if len(selected) != 1:
        raise ValueError("Selected candidate must occur exactly once in the saved experiment")
    record = selected[0]
    if record["circuit"]["recorded_netlist"] is None:
        raise ValueError("Circuit Analysis requires a saved netlist; defaults are never substituted")
    source = Path(experiment_directory).resolve()
    evidence = []
    for artifact in record["evidence"]:
        path = _inside(source / artifact["artifact_id"], source)
        available = artifact["access_status"] == "available" and path.is_file()
        evidence.append({"artifact_id": artifact["artifact_id"],
                         "access_status": "available" if available else "missing",
                         "content_status": artifact["content_status"],
                         "content_sha256": artifact["content_sha256"],
                         "href": quote(os.path.relpath(path, output_directory).replace(os.sep, "/"), safe="/.")
                                 if available else None})
    # All references below are already experiment-relative WP1 references. Do not
    # embed execution commands, environment, skip/error prose or original JSON blobs.
    analyses = {name: {k: stage[k] for k in (
        "process_started", "source_executed", "completion_state", "return_code",
        "measurement_status", "attempt_id", "attempt_id_source", "attempt_id_ledger_verified",
        "failure_recorded", "execution_ref")} for name, stage in record["analyses"].items()}
    ac = record["ac_response"]
    response = None
    if ac is not None:
        response = {"samples": [{k: sample[k] for k in (
            "frequency_Hz", "gain_real", "gain_imag", "magnitude_V_per_V", "magnitude_dB", "phase_deg")}
                                for sample in ac["samples"]],
                    "reference": {k: ac["reference"][k] for k in (
                        "frequency_Hz", "magnitude_V_per_V", "magnitude_dB", "phase_deg", "valid")},
                    "cutoff": {k: copy.deepcopy(ac["cutoff"].get(k)) for k in (
                        "upper_3dB_Hz", "status", "drop_dB", "target_dB", "bracket_Hz")}}
    result = {"view_kind": "candidate_analysis", "canonical_schema": data["schema"],
              "experiment": {k: copy.deepcopy(experiment[k]) for k in (
                  "experiment_id", "source_format", "evidence_kind", "seed", "identity_completeness",
                  "evaluation_completed", "front_completeness")},
              "record": {"identity": copy.deepcopy(record["identity"]),
                         "circuit": {"inputs": copy.deepcopy(record["circuit"]["inputs"]),
                                     "recorded_netlist": copy.deepcopy(record["circuit"]["recorded_netlist"]),
                                     "netlist_status": record["circuit"]["netlist_status"]},
                         "analyses": analyses, "measurements": copy.deepcopy(record["measurements"]),
                         "engineering": {k: record["engineering"][k] for k in (
                             "source_status", "region", "dc_validity", "ac_validity", "bandwidth_status",
                             "source_diagnostic_only", "display_usage")},
                         "optimisation": {"feasibility": record["optimisation"]["feasibility"],
                                          "display_availability": copy.deepcopy(record["optimisation"]["display_availability"]),
                                          "pareto": copy.deepcopy(record["optimisation"]["pareto"])}},
              "response": response, "evidence": evidence}
    if experiment["source_format"] == "grid":
        # Grid-only presentation fields. Keep the accepted Random projection intact.
        result["experiment"].update({k: copy.deepcopy(experiment[k]) for k in (
            "authority_confirmed", "authority_refs", "authority_scope")})
        result["record"]["engineering"]["exclusion_reasons"] = copy.deepcopy(
            record["engineering"]["exclusion_reasons"])
    return result


def build(output=None, experiment=None, candidate=DEFAULT_CANDIDATE, *, workspace=ROOT):
    workspace = Path(workspace).resolve()
    if not isinstance(candidate, str) or re.fullmatch(r"candidate_\d{3}", candidate) is None:
        raise ValueError("Use one exact candidate_NNN identifier")
    if experiment is None:
        raise ValueError("Provide an explicit saved experiment; no developer history is discovered")
    source = _inside(experiment, workspace)
    destination = _inside(output or workspace / "outputs" / ("analysis_workbench_" + uuid.uuid4().hex), workspace / "outputs")
    if destination == workspace / "outputs" or destination.exists() or destination.is_relative_to(source):
        raise ValueError("Output must be a new directory below outputs, outside the source experiment")
    data = presentation(load_experiment(source, workspace=workspace), candidate, source, destination)
    encoded = json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    # A second defence against accidentally adding private path metadata later.
    if re.search(r"[A-Za-z]:[\\/]|file://", encoded, re.I):
        raise ValueError("Presentation contains an unexpected absolute filesystem path")
    replacements = {
        "__BUILD_STATE__": "ready",
        "__DATA__": encoded,
        "__STYLES__": (ROOT / "ui/styles.css").read_text(encoding="utf-8"),
        "__ANALYSIS_STYLES__": (ROOT / "ui/analysis_workbench.css").read_text(encoding="utf-8"),
        "__APP__": (ROOT / "ui/app.js").read_text(encoding="utf-8"),
        "__ANALYSIS_APP__": (ROOT / "ui/analysis_workbench.js").read_text(encoding="utf-8"),
    }
    template = (ROOT / "ui/analysis_workbench.template.html").read_text(encoding="utf-8")
    html = render_template(template, replacements)
    destination.mkdir(parents=True, exist_ok=False)
    target = destination / "index.html"
    with target.open("x", encoding="utf-8") as handle:
        handle.write(html)
    return target, data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", type=Path, required=True, help="Existing Random or Grid experiment inside this workspace")
    parser.add_argument("--candidate", default=DEFAULT_CANDIDATE, help="One exact saved candidate_NNN identifier")
    parser.add_argument("--output", type=Path, help="New directory below outputs; existing directories are refused")
    args = parser.parse_args(argv)
    try:
        target, data = build(args.output, args.experiment, args.candidate)
    except (OSError, ValueError) as error:
        message = str(error) if isinstance(error, ContractError) else type(error).__name__
        print("Workbench not generated: " + message)
        return 1
    print("Open in a browser: " + target.as_uri())
    print("Saved candidate: " + data["record"]["identity"]["record_id"])
    print("Offline view only; no SPICE or ranking was run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

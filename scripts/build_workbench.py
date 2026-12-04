"""Build a private, offline viewer from retained Phase 2A results. Never run SPICE."""

import argparse
import json
import os
import hashlib
from pathlib import Path
from urllib.parse import quote

from engineering_trace import close, engineering_quantities, parse_circuit, rejection_explanation
from run_common_source import parse_op_raw


ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = {
    "illustrative": ROOT / "outputs/phase2a_20261015T182352Z_40wol0wx",
    "zero": ROOT / "outputs/phase2a_20261015T182327Z_fq2_t5uj",
}


def workspace_path(path):
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(ROOT):
        raise ValueError("Viewer inputs and output must stay inside AnalogOpt")
    return resolved


def load_case(directory, output_directory):
    directory = workspace_path(directory)
    summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if not summary.get("completed") or not summary.get("execution_success"):
        raise ValueError("Only completed, validated sweep records may be displayed")

    def link(path):
        path = workspace_path(path)
        if not path.is_file():
            raise FileNotFoundError(path)
        return quote(os.path.relpath(path, output_directory).replace(os.sep, "/"), safe="/.")

    rows = []
    for index, row in enumerate(summary["rows"]):
        point = workspace_path(row["result_directory"])
        detail = json.loads((point / "result.json").read_text(encoding="utf-8"))
        # Check the displayed summary against its source record, without fabricating samples.
        for field in ("RD_ohm", "VBIAS_V", "gain_real_V_per_V", "bandwidth_Hz", "power_W", "status"):
            if detail["summary"][field] != row[field]:
                raise ValueError("Summary/source disagreement: " + field)
        ac = detail.get("ac", {})
        op_path, ac_path = point / "op/circuit.cir", point / "ac/circuit.cir"
        op_text, ac_text = op_path.read_text(encoding="utf-8"), ac_path.read_text(encoding="utf-8")
        circuit, ac_circuit = parse_circuit(op_text), parse_circuit(ac_text)
        if circuit != ac_circuit:
            raise ValueError("DC and AC netlists describe different circuits")
        if circuit["parameters"] != detail["parameters"]:
            raise ValueError("Actual netlist parameters disagree with result metadata")
        if circuit["capacitances_F"] != detail["capacitances_F"]:
            raise ValueError("Actual netlist capacitances disagree with result metadata")
        if not close(circuit["RD_ohm"], row["RD_ohm"]) or not close(circuit["VBIAS_V"], row["VBIAS_V"]):
            raise ValueError("Actual netlist disagrees with selected design point")
        engineering = engineering_quantities(parse_op_raw(point / "op/circuit.raw"), circuit)
        for key, value in {**engineering["DC"], **{k: engineering["MOSFET"][k] for k in ("VGS_V", "VDS_V")},
                           "power_W": engineering["power_W"], "saturation_margin_V": engineering["saturation_margin_V"]}.items():
            if not close(value, row[key]):
                raise ValueError("Raw DC / summary disagreement: " + key)
        if engineering["region"] != row["region"] or not close(engineering["MOSFET"]["VT_V"], row["VTO_V"]):
            raise ValueError("Region/threshold disagrees with the raw data and actual model")
        rows.append({
            **{key: value for key, value in row.items() if key != "result_directory"},
            "id": index, "source": point.relative_to(ROOT).as_posix(),
            "response": [[sample["frequency_Hz"], sample["magnitude_dB"], sample["phase_deg"]]
                         for sample in ac.get("samples", [])],
            "reference": ac.get("reference", {}), "cutoff": ac.get("cutoff", {}),
            "engineering": engineering, "circuit": circuit,
            "rejection": rejection_explanation(row, engineering, circuit),
            "netlists": {"op": op_text, "ac": ac_text,
                         "op_sha256": hashlib.sha256(op_path.read_bytes()).hexdigest(),
                         "ac_sha256": hashlib.sha256(ac_path.read_bytes()).hexdigest()},
            "links": {"json": link(point / "result.json"), "raw": link(point / "ac/circuit.raw"),
                      "op_raw": link(point / "op/circuit.raw"), "ac_netlist": link(point / "ac/circuit.cir"),
                      "netlist": link(point / "op/circuit.cir"), "log": link(point / "ac/circuit.log")},
        })
    return {"manifest": manifest, "rows": rows, "counts": summary["counts"],
            "links": {"rd": link(directory / "rd_sweep.csv"), "vbias": link(directory / "vbias_sweep.csv"),
                      "summary": link(directory / "summary.json")},
            "source": directory.relative_to(ROOT).as_posix()}


def build(output_directory, case_directories):
    output_directory = workspace_path(output_directory)
    cases = {name: load_case(path, output_directory) for name, path in case_directories.items()}
    data = {"cases": cases, "measurement_note": "Retained real LTspice records. This viewer does not run simulations."}
    shell = (ROOT / "ui/workbench.template.html").read_text(encoding="utf-8")
    css = (ROOT / "ui/styles.css").read_text(encoding="utf-8")
    script = (ROOT / "ui/app.js").read_text(encoding="utf-8")
    embedded = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    result = (shell.replace("__BUILD_STATE__", "ready").replace("__STYLES__", css)
              .replace("__DATA__", embedded).replace("__APP__", script))
    output_directory.mkdir(parents=True, exist_ok=True)
    destination = output_directory / "index.html"
    destination.write_text(result, encoding="utf-8")
    return destination, sum(len(case["rows"]) for case in cases.values())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--illustrative", type=Path, required=True)
    parser.add_argument("--zero", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "outputs/workbench")
    args = parser.parse_args(argv)
    destination, count = build(args.output, {"illustrative": args.illustrative, "zero": args.zero})
    print("Offline workbench: " + str(destination))
    print("Validated source rows embedded: " + str(count))


if __name__ == "__main__":
    main()

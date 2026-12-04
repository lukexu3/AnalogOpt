"""Read-only consistency checks for the known common-source topology, not general SPICE parsing."""

import math
import re


def close(a, b):
    return math.isclose(a, b, rel_tol=1e-8, abs_tol=1e-12)


def parse_circuit(text):
    lines = [line.split(";", 1)[0].strip() for line in text.splitlines()[1:]]
    lines = [line for line in lines if line and not line.startswith("*")]
    allowed = {".param", ".model", ".temp", ".op", ".ac", ".end"}
    if any(line.split()[0].lower() not in allowed for line in lines if line.startswith(".")):
        raise ValueError("Unsupported SPICE directive; Circuit View cannot verify imported or altered topology")
    analyses = [line for line in lines if line.split()[0].lower() in {".op", ".ac"}]
    if len(analyses) != 1:
        raise ValueError("Expected exactly one DC or AC analysis")
    declarations = [line for line in lines if line.lower().startswith(".param ")]
    if len(declarations) != 1:
        raise ValueError("Circuit View requires one supported .param declaration")
    parameters = {}
    for token in declarations[0].split()[1:]:
        name, value = token.split("=", 1)
        if name in parameters:
            raise ValueError("Duplicate netlist parameter")
        parameters[name] = float(value)
    if not all(math.isfinite(value) for value in parameters.values()):
        raise ValueError("Non-finite netlist parameter")

    def number(token):
        value = parameters[token[1:-1]] if token.startswith("{") and token.endswith("}") else float(token)
        if not math.isfinite(value):
            raise ValueError("Non-finite component value")
        return value

    devices = {}
    for line in lines:
        if not line.startswith("."):
            tokens = line.split()
            name = tokens[0].upper()
            if name in devices:
                raise ValueError("Duplicate device: " + name)
            devices[name] = tokens
    required = {"VDD", "VGATE", "RD", "M1", "VSOURCE"}
    if not required.issubset(devices) or set(devices) - required - {"C_CGS", "C_CGD", "C_CDB"}:
        raise ValueError("Circuit View cannot represent this device set; do not reuse a stale drawing")
    for name, pins in (("VDD", ["supply", "0"]), ("VGATE", ["g", "0"]),
                       ("RD", ["supply", "d"]), ("VSOURCE", ["s", "0"])):
        if devices[name][1:3] != pins:
            raise ValueError("Circuit View topology mismatch: " + name)
    if (devices["M1"][1:6] != ["d", "g", "s", "s", "NMOS_GENERIC"] or
            len(devices["M1"]) != 8 or len(devices["RD"]) != 4):
        raise ValueError("Unsupported MOSFET body tie, model or geometry declaration")
    geometry = dict(token.split("=", 1) for token in devices["M1"][6:])
    if set(geometry) != {"W", "L"}:
        raise ValueError("Missing MOSFET geometry")
    model_lines = [line for line in lines if line.lower().startswith(".model ")]
    if len(model_lines) != 1:
        raise ValueError("Expected one explicit generic NMOS model")
    match = re.fullmatch(r"\.model\s+NMOS_GENERIC\s+NMOS\s*\((.*)\)", model_lines[0], re.I)
    if not match:
        raise ValueError("Unsupported model declaration")
    model = {name: number(value) for name, value in (token.split("=", 1) for token in match[1].split())}
    if set(model) != {"LEVEL", "VTO", "KP", "LAMBDA", "GAMMA"} or model["LEVEL"] != 1 or model["GAMMA"] != 0:
        raise ValueError("Region interpretation requires the verified Level-1 GAMMA=0 model")
    if any(not close(model[name], parameters[name]) for name in ("VTO", "KP", "LAMBDA")):
        raise ValueError("Model values disagree with netlist parameter declarations")
    if any(not close(number(geometry[name]), parameters[name]) for name in ("W", "L")):
        raise ValueError("Instance geometry disagrees with netlist parameter declarations")
    temperatures = [line for line in lines if line.lower().startswith(".temp ")]
    if len(temperatures) != 1 or float(temperatures[0].split()[1]) != 27:
        raise ValueError("Threshold interpretation requires the verified 27 C condition")
    supply = {}
    for name in ("VDD", "VGATE", "VSOURCE"):
        tokens = devices[name]
        if len(tokens) not in (5, 7) or tokens[3].upper() != "DC":
            raise ValueError("Unsupported voltage source: " + name)
        if len(tokens) == 7 and (name != "VGATE" or tokens[5].upper() != "AC" or number(tokens[6]) != 1):
            raise ValueError("Unsupported AC excitation")
        supply[name] = number(tokens[4])
    if supply["VSOURCE"] != 0:
        raise ValueError("Source must be grounded through the zero-volt sensor")
    rd = number(devices["RD"][3])
    if not close(rd, parameters["RD"]) or not close(supply["VDD"], parameters["VDD"]) or not close(supply["VGATE"], parameters["VBIAS"]):
        raise ValueError("Component values disagree with the documented sweep parameters")
    caps = {}
    for name, pins in (("cgs", ["g", "s"]), ("cgd", ["g", "d"]), ("cdb", ["d", "s"])):
        tokens = devices.get("C_" + name.upper())
        if tokens and (len(tokens) != 4 or tokens[1:3] != pins):
            raise ValueError("Capacitor topology mismatch: " + name)
        caps[name] = number(tokens[3]) if tokens else 0.0
        if caps[name] < 0:
            raise ValueError("Negative capacitance is not supported")
    components = [{"name": tokens[0], "nodes": tokens[1:5] if name == "M1" else tokens[1:3]}
                  for name, tokens in devices.items()]
    return {"parameters": parameters, "RD_ohm": rd, "VDD_V": supply["VDD"], "VBIAS_V": supply["VGATE"],
            "VSOURCE_V": supply["VSOURCE"], "W_m": number(geometry["W"]), "L_m": number(geometry["L"]),
            "model": model, "temperature_C": 27, "capacitances_F": caps, "components": components}


def engineering_quantities(values, circuit):
    vg, vd, vs, current = (values[name] for name in ("v(g)", "v(d)", "v(s)", "id(m1)"))
    vgs, vds, vt = vg - vs, vd - vs, circuit["model"]["VTO"]
    vov = vgs - vt
    region = ("unsupported_reverse_bias" if vds < 0 else "cutoff" if vov <= 0 else
              "triode" if vds < vov else "saturation")
    return {"DC": {"VG_V": vg, "VD_V": vd, "VS_V": vs, "ID_A": current},
            "MOSFET": {"VGS_V": vgs, "VDS_V": vds, "VT_V": vt, "VOV_V": vov},
            "region": region, "saturation_margin_V": vds-vov,
            "conditions": {"forward_VDS": vds >= 0, "above_threshold": vgs > vt, "VDS_ge_VOV": vds >= vov},
            "threshold_source": "Model VTO; LEVEL=1, GAMMA=0, body tied to source, 27 C; not a measured threshold",
            "power_W": -values["v(supply)"] * values["i(vdd)"]}


def rejection_explanation(row, engineering, circuit):
    """Presentation-only evidence for rejection; never change saved measurements or acceptance."""
    engineering, circuit = engineering or {}, circuit or {}
    dc, mos = engineering.get("DC", {}), engineering.get("MOSFET", {})
    values = {key: row.get(key) for key in ("RD_ohm", "VBIAS_V")}
    values.update({key: dc.get(key) for key in ("VG_V", "VD_V", "VS_V", "ID_A")})
    values.update({key: mos.get(key) for key in ("VGS_V", "VDS_V", "VT_V", "VOV_V")})
    finite = lambda value: isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    values = {key: value if finite(value) else None for key, value in values.items()}
    required = set(values) - {"ID_A"}
    missing = sorted(key for key in required if values[key] is None)
    report = {"confirmed": False, "region": None, "values": values,
              "evidence_status": "insufficient_data", "missing_fields": missing, "criteria": []}
    if missing:
        return report
    model = circuit.get("model", {})
    m1 = next((part for part in circuit.get("components", []) if part.get("name", "").upper() == "M1"), {})
    if (model.get("LEVEL") != 1 or model.get("GAMMA") != 0 or circuit.get("temperature_C") != 27 or
            m1.get("nodes") != ["d", "g", "s", "s"] or not finite(model.get("VTO"))):
        report["evidence_status"] = "unsupported_model"
        return report
    vgs, vds, vt, vov = (values[key] for key in ("VGS_V", "VDS_V", "VT_V", "VOV_V"))
    if not all((close(vgs, values["VG_V"] - values["VS_V"]),
                close(vds, values["VD_V"] - values["VS_V"]), close(vov, vgs-vt), close(vt, model["VTO"]))):
        report["evidence_status"] = "inconsistent_data"
        return report
    if vds < 0:
        report["evidence_status"] = "unsupported_reverse_bias"
        return report
    region = "cutoff" if vgs <= vt else "triode" if vds < vov else "saturation"
    if region != engineering.get("region") or region != row.get("region"):
        report["evidence_status"] = "inconsistent_data"
        return report
    report["criteria"] = [{"expression": "VGS > VT", "left_V": vgs, "right_V": vt, "passed": vgs > vt},
                          {"expression": "VDS >= VOV", "left_V": vds, "right_V": vov, "passed": vds >= vov}]
    if row.get("status") != "invalid_region" or region == "saturation":
        report["evidence_status"] = "other_failure"
        return report
    report.update(confirmed=True, region=region, evidence_status="confirmed")
    return report

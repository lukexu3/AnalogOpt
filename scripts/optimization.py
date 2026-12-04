"""Phase 2B deterministic, finite-grid Pareto policy. No simulation or random search."""

import math


OBJECTIVES = {"gain_magnitude_V_per_V": "maximize", "bandwidth_Hz": "maximize", "power_W": "minimize"}


def grid_candidates(rd_values, bias_values, baseline=(2000, 2)):
    pairs = [(rd, bias) for rd in rd_values for bias in bias_values]
    if len(set(pairs)) != len(pairs) or baseline not in pairs:
        raise ValueError("Grid must be unique and include the baseline")
    if any(not math.isfinite(v) or v <= 0 for pair in pairs for v in pair):
        raise ValueError("This optimization grid requires finite positive parameters")
    rows = [{"id": "candidate_{:03d}".format(i), "RD_ohm": rd, "VBIAS_V": bias} for i, (rd, bias) in enumerate(pairs)]
    return sorted(rows, key=lambda row: (row["RD_ohm"], row["VBIAS_V"]) != baseline)


def feasibility(row):
    reasons = []
    if row.get("diagnostic_only"):
        reasons.append("diagnostic_only")
    if row.get("status") != "valid":
        reasons.append(row.get("status", "missing_status"))
    if row.get("region") != "saturation" or not row.get("dc_validated"):
        reasons.append("DC not validated in saturation")
    if not row.get("ac_validated"):
        reasons.append("AC not validated")
    if row.get("bandwidth_status") != "found":
        reasons.append("bandwidth unavailable: " + str(row.get("bandwidth_status")))
    for name in OBJECTIVES:
        value = row.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            reasons.append("Missing/nonpositive/nonfinite objective: " + name)
    return {"optimization_feasible": not reasons, "exclusion_reasons": reasons,
            "objectives": {key: row[key] for key in OBJECTIVES} if not reasons else None}


def pareto_front(rows):
    """Exact stored floats; equal objective vectors are retained, never rounded before ranking."""
    valid = [row for row in rows if feasibility(row)["optimization_feasible"]]

    def dominates(a, b):
        av = (a["gain_magnitude_V_per_V"], a["bandwidth_Hz"], -a["power_W"])
        bv = (b["gain_magnitude_V_per_V"], b["bandwidth_Hz"], -b["power_W"])
        return all(x >= y for x, y in zip(av, bv)) and any(x > y for x, y in zip(av, bv))

    return sorted([row for row in valid if not any(dominates(other, row) for other in valid)],
                  key=lambda row: (row["RD_ohm"], row["VBIAS_V"], row["id"]))

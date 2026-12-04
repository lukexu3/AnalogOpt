"""WP1 runtime data contract and pure validation; no simulation, ranking or I/O.

This is a display contract, not an experiment format or a physical verification.
Numbers retain their recorded value, method, storage references and evidence scope.
"""

import math
from pathlib import PurePosixPath

from optimization import OBJECTIVES, feasibility


SCHEMA = "analogopt.workbench.v1"
REL_TOL = 1e-9
ABS_TOL = 1e-12
DB_TOL = 1e-6
PHASE_TOL_DEG = 1e-5
MISSING_REASONS = {"not_measured", "not_found", "source_missing", "not_recorded",
                   "not_applicable", "invalid", "unknown"}
MEASUREMENT_UNITS = {
    "VG_V": "V", "VD_V": "V", "VS_V": "V", "ID_A": "A", "VGS_V": "V", "VDS_V": "V",
    "VT_V": "V", "VOV_V": "V", "saturation_margin_V": "V",
    "gain_real_V_per_V": "V/V", "gain_imag_V_per_V": "V/V",
    "gain_magnitude_V_per_V": "V/V", "gain_dB": "dB", "gain_phase_deg": "deg",
    "reference_frequency_Hz": "Hz", "bandwidth_Hz": "Hz", "power_W": "W",
}


class ContractError(ValueError):
    """A recorded source or canonical value contradicts the WP1 contract."""


def require(condition, message):
    if not condition:
        raise ContractError(message)


def finite(value):
    try:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        return False


def close(a, b, *, rel=REL_TOL, absolute=ABS_TOL):
    """Retain the existing DC/bias comparison semantics; AC uses ac_close."""
    return finite(a) and finite(b) and math.isclose(a, b, rel_tol=rel, abs_tol=absolute)


def ac_close(a, b, *, rel=REL_TOL, absolute=ABS_TOL):
    """Frozen AC rule for real scalars and complex difference moduli."""
    if not all(isinstance(v, (int, float, complex)) and not isinstance(v, bool)
               and finite(v.real) and finite(v.imag) for v in (a, b)):
        return False
    return abs(a - b) <= absolute + rel * max(abs(a), abs(b))


def reference(artifact, pointer=""):
    return {"artifact_id": artifact, "pointer": pointer}


def quantity(value, unit, kind, method, sources, upstream=(), *, reason="not_measured",
             integrity="consistent", scope="saved_record_consistency", availability=None):
    """Construct a checked value without replacing or rounding the supplied number."""
    state = availability or ("available" if value is not None else "unavailable")
    result = {"value": value, "unit": unit, "value_kind": kind, "method": method,
              "availability": state,
              "missing_reason": None if state == "available" else reason,
              "stored_source_refs": list(sources), "upstream_evidence_refs": list(upstream),
              "integrity_status": integrity, "integrity_scope": scope}
    validate_quantity(result)
    return result


def validate_quantity(q):
    fields = {"value", "unit", "value_kind", "method", "availability", "missing_reason",
              "stored_source_refs", "upstream_evidence_refs", "integrity_status", "integrity_scope"}
    require(isinstance(q, dict) and set(q) == fields, "Quantity fields are incomplete or unsupported")
    require(q["value"] is None or finite(q["value"]), "Quantity value must be finite or null")
    require(q["unit"] is None or isinstance(q["unit"], str) and bool(q["unit"]), "Invalid unit")
    require(q["value_kind"] in {"measured", "derived", "input", "unknown"}, "Invalid value kind")
    require(q["method"] is None or isinstance(q["method"], str) and bool(q["method"]), "Invalid method")
    require(q["availability"] in {"available", "unavailable", "unknown"}, "Invalid availability")
    require(q["integrity_status"] in {"consistent", "conflict", "not_checked"}, "Invalid integrity status")
    require(isinstance(q["integrity_scope"], str) and bool(q["integrity_scope"]), "Missing integrity scope")
    if q["availability"] == "available":
        require(finite(q["value"]) and q["unit"] is not None and q["missing_reason"] is None,
                "Available quantity requires a number, unit and no missing reason")
        require(q["integrity_status"] != "conflict", "Conflicting value cannot be available")
    else:
        require(q["missing_reason"] in MISSING_REASONS, "Unavailable/unknown value requires a reason")
    if q["integrity_status"] == "conflict":
        require(q["availability"] == "unavailable" and q["missing_reason"] == "invalid",
                "Conflicting value must be quarantined, not silently corrected")
    for name in ("stored_source_refs", "upstream_evidence_refs"):
        require(isinstance(q[name], list), "Source references must be lists")
        for ref in q[name]:
            require(isinstance(ref, dict) and set(ref) == {"artifact_id", "pointer"}, "Invalid source reference")
            require(isinstance(ref["artifact_id"], str) and bool(ref["artifact_id"]), "Missing artifact ID")
            require(isinstance(ref["pointer"], str) and (not ref["pointer"] or ref["pointer"].startswith("/")),
                    "Invalid JSON pointer")
    require(q["value"] is None or bool(q["stored_source_refs"]), "Recorded number needs a storage reference")


def validate_ac(response):
    """Check saved samples and cutoff evidence; never return replacement measurements."""
    require(isinstance(response, dict), "AC response must be an object")
    samples = response.get("samples")
    require(isinstance(samples, list) and len(samples) >= 3, "AC requires at least three saved samples")
    base = {"frequency_Hz", "gain_real", "gain_imag", "magnitude_V_per_V", "magnitude_dB", "phase_deg"}
    io = {"input_real_V", "input_imag_V", "output_real_V", "output_imag_V"}
    previous = 0
    for sample in samples:
        require(isinstance(sample, dict) and base <= set(sample), "Incomplete AC sample")
        f = sample["frequency_Hz"]
        require(finite(f) and f > previous, "AC frequency must be positive and strictly increasing")
        previous = f
        require(all(finite(sample[k]) for k in ("gain_real", "gain_imag", "magnitude_V_per_V")),
                "Nonfinite AC complex gain/magnitude")
        gain = complex(sample["gain_real"], sample["gain_imag"])
        magnitude = math.hypot(gain.real, gain.imag)
        require(sample["magnitude_V_per_V"] >= 0 and ac_close(sample["magnitude_V_per_V"], magnitude),
                "AC magnitude contradicts complex gain")
        if magnitude == 0:
            require(sample["magnitude_V_per_V"] == 0 and sample["magnitude_dB"] is None
                    and sample["phase_deg"] is None, "Zero gain requires null dB and phase")
        else:
            require(sample["magnitude_V_per_V"] > 0, "Nonzero gain cannot have zero saved magnitude")
            require(ac_close(sample["magnitude_dB"], 20 * math.log10(magnitude), rel=0, absolute=DB_TOL),
                    "AC dB contradicts complex gain")
            require(finite(sample["phase_deg"]), "Missing/nonfinite AC phase")
            delta = math.remainder(sample["phase_deg"] - math.degrees(math.atan2(gain.imag, gain.real)), 360)
            require(ac_close(delta, 0, rel=0, absolute=PHASE_TOL_DEG), "AC phase contradicts complex gain")
        present = io & set(sample)
        require(not present or present == io, "Partial saved AC input/output tuple")
        if present:
            require(all(finite(sample[k]) for k in io), "Nonfinite AC input/output")
            vin = complex(sample["input_real_V"], sample["input_imag_V"])
            vout = complex(sample["output_real_V"], sample["output_imag_V"])
            require(vin != 0, "Zero saved AC input")
            expected = vout / vin
            require(ac_close(gain, expected),
                    "AC gain contradicts saved V(out)/V(in)")
    first, last = samples[0], samples[-1]
    ref, cutoff = response.get("reference"), response.get("cutoff")
    require(isinstance(ref, dict) and type(ref.get("valid")) is bool and isinstance(cutoff, dict),
            "Missing AC reference/cutoff evidence")
    for key in ("frequency_Hz", "magnitude_V_per_V", "magnitude_dB", "phase_deg"):
        a, b = ref.get(key), first[key]
        if key == "phase_deg" and finite(a) and finite(b):
            same = ac_close(math.remainder(a - b, 360), 0, rel=0, absolute=PHASE_TOL_DEG)
        elif key == "frequency_Hz":
            same = finite(a) and a == b
        else:
            same = a is None and b is None or ac_close(a, b, rel=0 if key == "magnitude_dB" else REL_TOL,
                                                    absolute=DB_TOL if key == "magnitude_dB" else ABS_TOL)
        require(same, "AC reference differs from first sample")
    band = [s for s in samples if s["frequency_Hz"] <= first["frequency_Hz"] * 10 * (1 + 1e-9)]
    valid = (last["frequency_Hz"] >= first["frequency_Hz"] * 10 * (1 - 1e-9)
             and len(band) >= 3 and all(s["magnitude_dB"] is not None for s in band)
             and max(s["magnitude_dB"] for s in band) - min(s["magnitude_dB"] for s in band) <= .1)
    require(ref["valid"] == valid, "Saved low-frequency reference validity contradicts samples")
    require(cutoff.get("drop_dB") == 3.0, "Unsupported cutoff definition")
    if not valid:
        require(cutoff.get("status") == "reference_unavailable" and cutoff.get("upper_3dB_Hz") is None,
                "Invalid reference cannot supply a cutoff")
        return
    target = first["magnitude_V_per_V"] * 10 ** (-3 / 20)
    require(ac_close(cutoff.get("target_dB"), first["magnitude_dB"] - 3, rel=0, absolute=DB_TOL),
            "Cutoff threshold differs from reference minus 3.0 dB")
    crossing = next(([a["frequency_Hz"], b["frequency_Hz"]] for a, b in zip(samples, samples[1:])
                     if a["magnitude_V_per_V"] > target >= b["magnitude_V_per_V"]), None)
    if crossing is None:
        require(cutoff.get("status") == "not_found_within_sweep" and cutoff.get("upper_3dB_Hz") is None,
                "Unavailable bandwidth status contradicts saved samples")
    else:
        require(cutoff.get("status") == "found" and cutoff.get("bracket_Hz") == crossing
                and finite(cutoff.get("upper_3dB_Hz"))
                and crossing[0] <= cutoff["upper_3dB_Hz"] <= crossing[1],
                "Saved cutoff must lie in the first downward crossing bracket")


def validate_dataset(dataset):
    """Validate the canonical envelope and cross-record identities/references."""
    require(isinstance(dataset, dict) and dataset.get("schema") == SCHEMA, "Unsupported workbench schema")
    experiments, records = dataset.get("experiments"), dataset.get("records")
    require(isinstance(experiments, list) and isinstance(records, list), "Missing experiments/records")
    identities = [e["experiment_id"] for e in experiments]
    require(len(identities) == len(set(identities)), "Duplicate experiment identity")
    by_experiment = {e["experiment_id"]: e for e in experiments}
    for e in experiments:
        require(type(e["evaluation_completed"]) is bool, "Invalid evaluation completion flag")
        require(e["identity_completeness"] in {"complete", "incomplete"}, "Invalid identity completeness")
        require(e["front_completeness"] in {"complete", "incomplete", "unknown"}, "Invalid front completeness")
        require(len(e["record_ids"]) == len(set(e["record_ids"])), "Duplicate declared record identity")
        if e["front_completeness"] == "complete":
            require(e["evaluation_completed"] and e["identity_completeness"] == "complete"
                    and e["authority_confirmed"] is True and e["source_provisional"] is not True
                    and isinstance(e["saved_front_ids"], list), "Complete front lacks required authority/completion")
    seen = set()
    for record in records:
        identity = record["identity"]
        key = identity["experiment_id"], identity["record_id"]
        require(key not in seen and key[0] in by_experiment, "Duplicate or orphan record identity")
        seen.add(key)
        require(isinstance(key[1], str) and bool(key[1]), "Missing stable record identity")
        evidence = record["evidence"]
        artifact_ids = [a["artifact_id"] for a in evidence]
        require(len(artifact_ids) == len(set(artifact_ids)), "Duplicate artifact identity")
        for artifact in evidence:
            path = artifact["artifact_id"]
            require(isinstance(path, str) and bool(path) and not PurePosixPath(path).is_absolute()
                    and ".." not in PurePosixPath(path).parts and ":" not in path and "\\" not in path,
                    "Artifact identity must be experiment-relative")
            require(artifact["original_experiment_id"] == key[0], "Artifact belongs to another experiment")
        for q in list(record["measurements"].values()) + list(record["circuit"]["inputs"].values()):
            validate_quantity(q)
            for ref in q["stored_source_refs"] + q["upstream_evidence_refs"]:
                require(ref["artifact_id"] in artifact_ids, "Unresolved artifact reference")
        for name, unit in MEASUREMENT_UNITS.items():
            require(record["measurements"][name]["unit"] == unit, "Measurement unit mismatch: " + name)
        engineering, optimisation = record["engineering"], record["optimisation"]
        observation = optimisation["source_observation"]
        if observation is not None:
            require(isinstance(observation, dict) and set(observation["values"]) == set(OBJECTIVES)
                    and set(observation["mask"]) == set(OBJECTIVES), "Invalid canonical source observation")
            for k in OBJECTIVES:
                value = record["measurements"][k]["value"]
                require(observation["values"][k] == value and type(observation["mask"][k]) is bool
                        and observation["mask"][k] == finite(value), "Original observation contradicts saved quantity")
        flag = optimisation["feasibility"]
        require(flag is None or type(flag) is bool, "Invalid saved feasibility flag")
        if flag is not None:
            row = {k: record["measurements"][k]["value"] for k in OBJECTIVES}
            row.update(status=engineering["source_status"], region=engineering["region"],
                       dc_validated=engineering["dc_validity"], ac_validated=engineering["ac_validity"],
                       diagnostic_only=engineering["source_diagnostic_only"], bandwidth_status=engineering["bandwidth_status"])
            require(feasibility(row)["optimization_feasible"] == flag, "Canonical feasibility contradicts existing policy")
        for k in OBJECTIVES:
            require(type(optimisation["display_availability"].get(k)) is bool
                    and optimisation["display_availability"][k] == (record["measurements"][k]["availability"] == "available"),
                    "Display availability contradicts the quantity")
        p = record["optimisation"]["pareto"]
        require(p["membership"] is None or type(p["membership"]) is bool, "Pareto membership is tri-state")
        require(p["scope"] == key[0], "Pareto scope must be the source experiment")
        experiment = by_experiment[key[0]]
        known = experiment["front_completeness"] == "complete"
        require((p["membership"] is not None) == known, "Incomplete front cannot give known membership")
        if known:
            require(p["membership"] == p["lookup_in_saved_ids"] and p["membership_reason"] is None,
                    "Known Pareto membership differs from saved authoritative IDs")
            require(p["membership"] == (key[1] in experiment["saved_front_ids"]), "Membership differs from experiment front")
            require(not p["membership"] or flag is True, "Pareto member must be feasible")
        else:
            require(bool(p["membership_reason"]), "Unknown membership needs a reason")
        if record["ac_response"] is not None:
            validate_ac(record["ac_response"])
    for e in experiments:
        actual = {r["identity"]["record_id"] for r in records if r["identity"]["experiment_id"] == e["experiment_id"]}
        require(set(e["record_ids"]) == actual, "Declared and actual record identities differ")
    return dataset

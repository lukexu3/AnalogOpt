"""Strict ASCII AC raw parsing and gain/cutoff extraction; no simulation calls."""

import cmath
import math
import re

from run_smoke import read_log


NUMBER = r"[+-]?(?:(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?|inf|nan)"
PAIR = re.compile(r"\s*(?:\(\s*)?(" + NUMBER + r")\s*,\s*(" + NUMBER + r")(?:\s*\))?\s*", re.I)


def parse_complex(text):
    text = text.strip()
    if text.startswith("(") != text.endswith(")"):
        raise ValueError("Unbalanced complex-value parentheses")
    match = PAIR.fullmatch(text)
    if not match:
        raise ValueError("Invalid real,imaginary AC value")
    value = complex(float(match[1]), float(match[2]))
    if not math.isfinite(value.real) or not math.isfinite(value.imag):
        raise ValueError("Non-finite AC value")
    return value


def parse_ac_raw(path):
    text = read_log(path)
    if "Binary:" in text or text.count("Values:") != 1:
        raise ValueError("Expected one ASCII AC plot, not binary or concatenated plots")
    header, block = text.split("Values:")
    fields = {}
    for key in ("Plotname", "Flags", "No. Variables", "No. Points"):
        matches = re.findall(r"^" + re.escape(key) + r":\s*([^\r\n]+)", header, re.M)
        if len(matches) != 1:
            raise ValueError("Missing/duplicate raw header: " + key)
        fields[key] = matches[0].strip()
    flags = set(fields["Flags"].split())
    if (fields["Plotname"] != "AC Analysis" or "complex" not in flags or
            not flags.issubset({"complex", "forward", "log"})):
        raise ValueError("Expected a complex AC Analysis")
    variable_count, point_count = int(fields["No. Variables"]), int(fields["No. Points"])
    tables = re.split(r"^Variables:[ \t]*\r?$", header, flags=re.M)
    if variable_count < 2 or point_count < 2 or len(tables) != 2:
        raise ValueError("Invalid AC dimensions or variable table")
    table = re.findall(r"^\s*(\d+)\s+(\S+)\s+(\S+)\s*$", tables[1], re.M)
    names = [entry[1].lower() for entry in table]
    if (len(table) != variable_count or len(set(names)) != variable_count or
            [int(entry[0]) for entry in table] != list(range(variable_count)) or
            names[0] != "frequency"):
        raise ValueError("Invalid variable indexes/names or frequency column")
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    if len(lines) != variable_count * point_count:
        raise ValueError("Truncated or extra AC samples")
    points = []
    previous_frequency = 0
    for index in range(point_count):
        chunk = lines[index * variable_count:(index + 1) * variable_count]
        first = chunk[0].split(maxsplit=1)
        if len(first) != 2 or first[0] != str(index):
            raise ValueError("Invalid AC point index")
        numbers = [parse_complex(first[1])] + [parse_complex(line) for line in chunk[1:]]
        frequency = numbers[0]
        if frequency.imag != 0 or frequency.real <= previous_frequency:
            raise ValueError("Frequencies must be positive, real and strictly increasing")
        points.append({"frequency_Hz": frequency.real, "values": dict(zip(names[1:], numbers[1:]))})
        previous_frequency = frequency.real
    return points


def extract_response(points, input_node="g", output_node="d"):
    rows = []
    for point in points:
        vin, vout = point["values"]["v(" + input_node + ")"], point["values"]["v(" + output_node + ")"]
        if abs(vin) == 0:
            raise ValueError("Zero AC input; cannot calculate V(out)/V(in)")
        gain = vout / vin
        if not math.isfinite(gain.real) or not math.isfinite(gain.imag) or not math.isfinite(abs(gain)):
            raise ValueError("Non-finite gain")
        magnitude = abs(gain)
        rows.append({"frequency_Hz": point["frequency_Hz"], "gain_real": gain.real,
                     "gain_imag": gain.imag, "magnitude_V_per_V": magnitude,
                     "magnitude_dB": 20 * math.log10(magnitude) if magnitude else None,
                     "phase_deg": math.degrees(cmath.phase(gain)) if magnitude else None,
                     "input_real_V": vin.real, "input_imag_V": vin.imag,
                     "output_real_V": vout.real, "output_imag_V": vout.imag})
    if len(rows) < 3:
        raise ValueError("At least three AC points are required")
    low = rows[0]
    reference = {"definition": "First sample; require first frequency decade flat within 0.1 dB",
                 "frequency_Hz": low["frequency_Hz"], "magnitude_V_per_V": low["magnitude_V_per_V"],
                 "magnitude_dB": low["magnitude_dB"], "phase_deg": low["phase_deg"], "valid": False}
    cutoff = {"upper_3dB_Hz": None, "status": "reference_unavailable", "drop_dB": 3.0,
              "definition": "First downward crossing of reference magnitude minus exactly 3.0 dB"}
    band = [row for row in rows if row["frequency_Hz"] <= low["frequency_Hz"] * 10 * (1 + 1e-9)]
    if (rows[-1]["frequency_Hz"] < low["frequency_Hz"] * 10 * (1 - 1e-9) or
            len(band) < 3 or any(row["magnitude_dB"] is None for row in band)):
        reference["reason"] = "Insufficient nonzero samples covering the first decade"
    elif max(row["magnitude_dB"] for row in band) - min(row["magnitude_dB"] for row in band) > 0.1:
        reference["reason"] = "No verified low-frequency plateau; lower the sweep start"
    else:
        reference["valid"] = True
        target_db = low["magnitude_dB"] - 3.0
        target_mag = low["magnitude_V_per_V"] * 10**(-3 / 20)
        cutoff.update({"status": "not_found_within_sweep", "target_dB": target_db})
        for left, right in zip(rows, rows[1:]):
            if left["magnitude_V_per_V"] > target_mag >= right["magnitude_V_per_V"]:
                if right["magnitude_dB"] is None:
                    fraction = ((left["magnitude_V_per_V"] - target_mag) /
                                (left["magnitude_V_per_V"] - right["magnitude_V_per_V"]))
                    method = "Linear magnitude versus log10 frequency (zero endpoint)"
                else:
                    fraction = (target_db - left["magnitude_dB"]) / (right["magnitude_dB"] - left["magnitude_dB"])
                    method = "Linear dB versus log10 frequency"
                frequency = 10**(math.log10(left["frequency_Hz"]) + fraction *
                                 (math.log10(right["frequency_Hz"]) - math.log10(left["frequency_Hz"])))
                cutoff.update({"upper_3dB_Hz": frequency, "status": "found", "interpolation": method,
                               "bracket_Hz": [left["frequency_Hz"], right["frequency_Hz"]]})
                break
    return {"gain_definition": "V(d)/V(g); ideal voltage drive, no resistive output load",
            "reference": reference, "cutoff": cutoff, "samples": rows,
            "phase_convention": "Principal phase in degrees (-180 to +180); not unwrapped"}

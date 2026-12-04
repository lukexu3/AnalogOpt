"""Dependency-free SVG plots of recorded sweep rows; never fill missing measurements."""

from html import escape
import math
import textwrap


METRICS = (("gain_real_V_per_V", "Gain (signed real part, V/V)", 1, "gain"),
           ("bandwidth_Hz", "Upper -3 dB cutoff (MHz)", 1e-6, "bandwidth"),
           ("power_W", "DC supply power (mW)", 1000, "power"))


def make_plot(rows, variable, key, label, scale, subtitle):
    xkey = "RD_ohm" if variable == "RD" else "VBIAS_V"
    xlabel = "RD (ohm)" if variable == "RD" else "VBIAS (V)"
    ordered = sorted(rows, key=lambda row: row[xkey])
    xs = [row[xkey] for row in ordered]
    ys = [row[key] * scale for row in ordered if row.get(key) is not None]
    if not xs or not all(math.isfinite(x) for x in xs + ys):
        raise ValueError("Plot requires finite recorded data")
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = (min(ys), max(ys)) if ys else (0, 1)
    if xmin == xmax:
        xmin, xmax = xmin - .5, xmax + .5
    padding = (ymax - ymin) * .1 if ymax != ymin else max(abs(ymin) * .1, .1)
    ymin, ymax = ymin - padding, ymax + padding
    px = lambda x: 100 + 590 * (x - xmin) / (xmax - xmin)
    py = lambda y: 365 - 245 * (y - ymin) / (ymax - ymin)
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="780" height="510" viewBox="0 0 780 510">',
           '<rect width="780" height="510" fill="white"/>',
           '<g font-family="Arial,sans-serif" fill="#202b38">',
           '<text x="100" y="28" font-size="18">' + escape(label + " vs " + variable) + '</text>',
           '<text x="100" y="88" font-size="11">Real LTspice samples; red crosses are invalid-design diagnostics.</text>']
    subtitle_lines = textwrap.wrap(subtitle, width=100)
    for index, line in enumerate(subtitle_lines[:2]):
        if index == 1 and len(subtitle_lines) > 2:
            line = line[:96] + "..."
        svg.append('<text x="100" y="{}" font-size="11"><title>{}</title>{}</text>'.format(
            50 + 16 * index, escape(subtitle), escape(line)))
    for i in range(6):
        x = xmin + (xmax - xmin) * i / 5
        y = ymin + (ymax - ymin) * i / 5
        svg += ['<path d="M100,{0:.2f} H690" stroke="#e2e6eb"/>'.format(py(y)),
                '<text x="92" y="{:.2f}" text-anchor="end" font-size="11">{:.4g}</text>'.format(py(y) + 4, y),
                '<text x="{:.2f}" y="386" text-anchor="middle" font-size="11">{:.4g}</text>'.format(px(x), x)]
    svg += ['<path d="M100,110 V365 H690" fill="none" stroke="#364152"/>',
            '<text x="395" y="421" text-anchor="middle" font-size="13">' + escape(xlabel) + '</text>',
            '<text x="22" y="245" transform="rotate(-90 22 245)" text-anchor="middle" font-size="12">' + escape(label) + '</text>']
    previous = None
    for row in ordered:
        x = px(row[xkey])
        valid = row["status"] == "valid"
        y = py(row[key] * scale) if row.get(key) is not None else 400
        tooltip = escape("{}={}; status={}; value={}; {}".format(variable, row[xkey], row["status"], row.get(key), row.get("reason", "")))
        if valid and row.get(key) is not None:
            if previous:
                svg.append('<path d="M{:.2f},{:.2f} L{:.2f},{:.2f}" stroke="#1768ac"/>'.format(*previous, x, y))
            svg.append('<circle cx="{:.2f}" cy="{:.2f}" r="4" fill="#1768ac"><title>{}</title></circle>'.format(x, y, tooltip))
            previous = (x, y)
        else:
            previous = None
            if not valid:
                svg.append('<path d="M{0:.2f},{1:.2f} l8,8 m-8,0 l8,-8" stroke="#b3261e" stroke-width="2"><title>{2}</title></path>'.format(x - 4, y - 4, tooltip))
            else:
                svg.append('<circle cx="{:.2f}" cy="{:.2f}" r="4" fill="white" stroke="#687587"><title>{}</title></circle>'.format(x, y, tooltip))
    if not ys:
        svg.append('<text x="395" y="225" text-anchor="middle" font-size="14">No measured cutoff available; no bandwidth curve drawn.</text>')
    svg += ['<text x="100" y="453" font-size="12">Blue: valid design. Red cross: invalid design (not accepted).</text>',
            '<text x="100" y="475" font-size="12">Marks below axis: unavailable measurement, NOT a zero value.</text>',
            '</g></svg>']
    return "\n".join(svg)


def write_plots(directory, rows, subtitle):
    files = []
    for variable in ("RD", "VBIAS"):
        selected = [row for row in rows if row["sweep_variable"] == variable]
        for key, label, scale, short in METRICS:
            filename = short + "_vs_" + variable.lower() + ".svg"
            (directory / filename).write_text(make_plot(selected, variable, key, label, scale, subtitle), encoding="utf-8")
            files.append(filename)
    cards = "\n".join('<figure><img src="{}" alt="{}"/></figure>'.format(name, name) for name in files)
    html = ('<!doctype html><html lang="en"><meta charset="utf-8"><title>AnalogOpt Phase 2A sweep</title>'
            '<style>body{font:16px Arial;background:#f2f4f7;margin:24px}figure{margin:12px 0}img{max-width:100%;height:auto}</style>'
            '<h1>Phase 2A: real LTspice sweeps</h1><p>' + escape(subtitle) + '</p>'
            '<p>Capacitance assumptions are declared in manifest.json; no real-device prediction.</p>'
            '<p><a href="rd_sweep.csv">RD CSV</a> | <a href="vbias_sweep.csv">VBIAS CSV</a> | '
            '<a href="summary.json">Summary and baseline comparisons</a></p>' + cards + '</html>')
    (directory / "plots.html").write_text(html, encoding="utf-8")
    return files

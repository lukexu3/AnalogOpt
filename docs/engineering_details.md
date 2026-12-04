# AnalogOpt engineering details

**Try the demo:** Download or clone this repository, extract it if downloaded as a ZIP, then open the root `index.html` file in desktop Microsoft Edge.

**SPICE simulation automation, parameter exploration and saved-result analysis for a fixed NMOS common-source amplifier.**

AnalogOpt is an engineering research prototype for studying gain, bandwidth and DC power trade-offs while keeping circuit parameters, measurements, rejected designs and their evidence traceable.

This showcase includes the source code and an offline demonstration of saved simulation results. The "Local candidate" and "Not published" labels in the bundled demo describe its status when the snapshot was packaged. This distribution does not include a software license.

## Open the demo

Open [index.html](../index.html) in desktop Microsoft Edge. It redirects to [demo/static/index.html](../demo/static/index.html), which remains available as a direct fallback. No Python, LTspice, server or internet connection is needed.

Navigate to **Grid**, **Scan** or **Random**, select a candidate, then inspect **Circuit → DC → Bode → Performance → Evidence** and return to the results.

The demo browses saved results; it does not launch a simulation. It includes 100 records, 50,463 AC samples and 162 derived netlists, with no RAW/LOG files.

## Implemented capabilities

- DC operating-point and power measurements, plus AC gain, phase and bandwidth analysis for the fixed teaching circuit.
- RD/VBIAS scans, deterministic Grid/Pareto analysis, serial Random Search, launch budgets and saved execution records.
- Read-only data validation and linked multi-candidate analysis pages, preserving missing measurements and unknown Pareto membership.

This prototype does not implement arbitrary-circuit optimisation, MOBO, LLM circuit design or a mature mixed-signal platform.

## Safe first command

From the project root, using your Python interpreter:

```powershell
python -B scripts/run_random_search.py --seeds 0 --count 2
```

This prints a `plan_only_not_simulated` plan for two candidates: zero evaluations and zero LTspice launches. Python code uses the standard library. Real simulation separately requires Windows, a configured LTspice installation and explicit inputs and budgets.

## Project layout

| Directory | Purpose |
|---|---|
| `circuits/` | Teaching circuits and model declarations |
| `scripts/` | Simulation, measurement, exploration, data adapters and exporters |
| `tests/` | Offline tests and synthetic fixtures |
| `ui/` | Workbench templates, styles and interaction code |
| `demo/static/` | Pre-generated demonstration and its integrity manifest |
| `docs/` | Usage, architecture, provenance and limitations |

New runs can create their own `outputs/`; generated results are ignored by default.

## Validation and limits

**Historical preparation snapshot:** Windows x64 CPython 3.14.7 and 3.11.9 each recorded **182 passes and 7 skips**, plus **16 selected desktop Edge checks passed**. These results predate later package/UI changes; they are not results for the current test inventory or a complete 19-module regression. See [usage](usage.md#offline-tests-without-private-files) for the current selection and the meaning of skipped private-data checks.

A **2026-11-19 focused follow-up** ran four affected offline modules in both recorded Python environments: **112 passes, 4 expected private-data skips, no failures or errors per environment**. Five selected desktop Edge checks also passed. This remains partial coverage; the current 206-method broader selection was not rerun as a whole.

This preparation did not validate a new real-simulation chain or mobile adaptation. The LEVEL=1 model and assumed capacitors do not establish real-device performance.

[Usage and test commands](usage.md) · [Architecture](architecture.md) · [Data provenance](data-provenance.md) · [Limitations](limitations.md)

## Maintainer and contact

GitHub: [lukexu3](https://github.com/lukexu3)

Email: [lukexu3@outlook.com](mailto:lukexu3@outlook.com)

## Data behind the README figure

The [Bode figure](img/bode_comparison.png) uses saved AC voltage-gain samples from the [Phase 2B Grid dataset](../demo/static/dataset/phase2b_20261016T192835Z_tggxe_t6.json). The three designs share a 2 kΩ drain resistor and have different gate bias voltages.

| Saved record | RD | VBIAS | Reference gain | −3 dB bandwidth | DC power |
| --- | ---: | ---: | ---: | ---: | ---: |
| [candidate_019](../demo/static/grid/candidates/candidate_019/index.html) | 2 kΩ | 1.5 V | 0.74 dB | 52.41 MHz | 0.684 mW |
| [candidate_020](../demo/static/grid/candidates/candidate_020/index.html) | 2 kΩ | 2.0 V | 6.50 dB | 42.95 MHz | 2.696 mW |
| [candidate_021](../demo/static/grid/candidates/candidate_021/index.html) | 2 kΩ | 2.5 V | 9.61 dB | 42.66 MHz | 5.921 mW |

Each record has 801 saved samples from 1 Hz to 10 GHz. The figure shows the 321 stored samples per record in the displayed 100 kHz to 1 GHz window. Reference gain is the saved magnitude at 1 Hz. Each circle uses the bandwidth and target gain saved in that record's AC response. The three observations apply to these designs at this drain resistance. No new simulations were run for the figure.

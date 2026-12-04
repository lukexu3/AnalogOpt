# Architecture

AnalogOpt keeps the existing `circuits/`, `scripts/`, `tests/` and `ui/` module layout. The core uses no LLM or online service.

| Layer | Main modules | Responsibility |
|---|---|---|
| Circuit and execution | `circuits/`, `run_smoke`, `run_common_source`, `run_common_source_ac` | Fixed circuit definitions, LTspice execution and DC/AC records |
| Measurement and exploration | `ac_analysis`, `run_sweeps`, `optimization`, `run_optimization`, `random_search`, `benchmark` | Measurements, feasibility, parameter exploration, budgets and saved results |
| Read-only data contract | `workbench_schema`, `workbench_adapter`, `engineering_trace` | Validate and interpret saved records without repairing historical data |
| Presentation | `build_*workbench`, `build_circuit_view`, `ui/` | Export linked circuit, DC, Bode, performance and evidence views |
| Static packaging | `package_static_demo` | Package-contract and payload integrity checks |
| Tests | `tests/` | Offline contracts, synthetic fixtures and display-helper checks |

## Two operating paths

**Saved-result display:** the bundled HTML contains the required display data and local navigation. Opening it does not execute Python, evaluate a candidate or launch LTspice.

**New engineering runs:** explicit circuit inputs and execution configuration produce the user's own saved experiments under `outputs/`. Read-only adapters interpret those records, and exporters generate a new workbench. Missing inputs do not trigger a fallback to a developer's repository or private directory.

Random exports can retain linked Scan and Grid context when all three inputs are supplied. The dataset in the pre-generated demo is a presentation projection, not a complete reconstruction source for this execution path.

## Data semantics

Measurements, derived quantities, evidence availability, engineering feasibility and saved Pareto membership remain distinct. Missing values remain null; incomplete or unauthoritative Pareto evidence remains unknown. Display exporters do not rerun simulations or recalculate saved fronts.

The local showcase package uses `build-public` / `verify-public`. The older `build` / `verify` modes implement a different archive contract requiring its original RAW/LOG scope; these modes are not interchangeable.

See [usage](usage.md) for explicit inputs and [provenance](data-provenance.md) for the included data.

# Usage

## View the saved demonstration

Double-click [index.html](../index.html), the repository's root launcher, in desktop Microsoft Edge. It redirects to [demo/static/index.html](../demo/static/index.html), also available directly. Choose Grid, Scan or Random, select a record, open its analysis and use the return link.

The self-contained pages work from local files. They need no Python, LTspice, server or internet connection and perform no new candidate evaluation.

Evidence labels have distinct meanings:

- **Packaged:** an included derived netlist with a local link.
- **Not Packaged:** the historical source was available, but its bytes are not included; no open link is offered.
- **Source Missing:** the saved source evidence was unavailable; no replacement is invented.

## Python and a safe Plan

Use your own Windows Python installation. Recorded environments are CPython 3.14.7 and 3.11.9, both x64; this is not a claim that every Python version or Windows configuration is verified. The Python framework uses the standard library.

Run from the project root:

```powershell
python -B scripts/run_random_search.py --seeds 0 --count 2
```

The status is `plan_only_not_simulated`. Two parameter proposals are printed; no measurements, experiment summary or Pareto results are produced, and LTspice is not launched.

To check only the bundled static package:

```powershell
python -B scripts/package_static_demo.py verify-public demo/static
```

This verifies the candidate package contract and integrity, not physical correctness, Git provenance or publication permission.

## Offline tests without private files

Run the following commands from the project root in PowerShell. Python `unittest` is built in; no private runner is required. A writable operating-system temporary directory is needed. Package corruption tests use temporary copies of the bundled `demo/static`.

A focused package-test command is:

```powershell
python -B -m unittest discover -s tests -p test_static_demo_package.py -v
```

The 2026-11-19 evidence-label and packaging follow-up used this narrower selection:

```powershell
Push-Location tests
try {
    python -B -m unittest -v test_grid_workbench test_random_workbench test_exploration_workbench test_static_demo_package
} finally {
    Pop-Location
}
```

With the existing Node.js prerequisite, the saved follow-up results were **116 tests run: 112 passes and 4 expected private-history skips in each recorded Python environment**. These are results for these four modules, not the entire selection below.

For the current broader targeted selection, explicitly select these classes. This is the maintained selection below, not an exact reproduction of the earlier 189-method snapshot:

```powershell
Push-Location tests
try {
    $cases = @(
        'test_analysis_workbench.AnalysisWorkbenchTests'
        'test_analysis_workbench.DisplayMathTests'
        'test_analysis_workbench.ExplicitAnalysisInputTests'
        'test_exploration_workbench.ExplorationWorkbenchTests'
        'test_exploration_workbench.ExplorationDisplayTests'
        'test_exploration_workbench.ExplicitScanInputTests'
        'test_grid_workbench.GridWorkbenchTests'
        'test_grid_workbench.GridDisplayTests'
        'test_grid_workbench.ExplicitGridInputTests'
        'test_random_workbench.RandomWorkbenchTests'
        'test_random_workbench.HistoricalRandomTests'
        'test_random_workbench.RandomDisplayTests'
        'test_random_workbench.ExplicitRandomContextTests'
        'test_workbench.WorkbenchTests'
        'test_workbench.ExplicitLegacyInputTests'
        'test_sweeps.SweepTests'
        'test_sweeps.ExplicitSweepBaselineTests'
        'test_optimization.ParetoPolicyTests'
        'test_optimization.StagedExecutionTests'
        'test_optimization.ExplicitGridBaselineTests'
        'test_static_demo_package.PackageChecks'
        'test_static_demo_package.PublicPreparationChecks'
        'test_static_demo_package.PublicContractSeparationTests'
    )
    python -B -m unittest -v $cases
} finally {
    Pop-Location
}
```

As of 2026-11-19, these 23 classes declare **206 test methods** after the focused package, entry and evidence-label additions. This is a static inventory, not a test-execution result. The earlier **189-method** preparation snapshot recorded 182 passes and 7 skips; its totals must not be applied to the current selection. The classes cover exporters, explicit-input contracts, display helpers, synthetic scan/Grid execution and package integrity. They do not select `EdgeNavigationRegressionTests`, which can start a browser. Avoid unfiltered discovery when intending to run only these offline checks.

Node.js on PATH is optional for the pure JavaScript display-helper tests. Without Node, those checks skip; Node is not needed to open the demo. Seven historical-data checks skipped in each saved run because original experiment directories or older pages are not bundled. Additional skips can occur when Node is absent. A skip is not a pass. Missing bundled demo files produce package-test errors, not an automatic historical-data skip.

The saved Windows x64 runs each recorded 182 passes and 7 skips, with no failures or errors. This was not the complete 19-module regression. The full class selection was not rerun for the 2026-11-19 follow-up; only the four modules above and five selected desktop entry/evidence/analysis checks were executed. The saved broader runs used process/write guards. These examples do not claim a new full regression.

## Explicit experiment inputs

Exporters require saved experiments in the adapter's original formats, inside this project workspace. They do not search a developer's historical directories. Create new output destinations below your own `outputs/`; existing destinations are refused.

| Exporter | Required input options |
|---|---|
| `build_analysis_workbench.py` | `--experiment`; optional `--candidate` |
| `build_grid_workbench.py` | `--experiment` |
| `build_exploration_workbench.py` | `--scans` and linked `--grid`, or explicit `--no-grid` |
| `build_random_workbench.py` | `--randoms`, linked `--scans` and `--grid`; explicit `--random-only` omits the context |
| `build_workbench.py` | `--illustrative` and `--zero` |

Example after you have created your own compatible Random, Scan and Grid experiments:

```powershell
python -B scripts/build_random_workbench.py --randoms outputs/my_random --scans outputs/my_scan --grid outputs/my_grid --output outputs/new_workbench
```

These input paths are examples, not bundled experiment directories. `demo/static/dataset` contains display projections, not complete original experiments, and cannot replace the adapter inputs.

To copy and verify an existing candidate without rebuilding experiments:

```powershell
python -B scripts/package_static_demo.py build-public outputs/new_demo_copy --source demo/static
```

The destination must not exist. This copies the static candidate; it does not reconstruct the original experiments from RAW or projections.

## Real simulation tools

Real runs require your own configured LTspice installation, completed first-run setup, appropriate model inputs and explicit launch budgets. Scan/Grid live runs require a verified matching `--baseline-result`; Grid `--replay` does not require an unrelated Live baseline.

`scripts/run_smoke.py` is retained as a basic resistor-circuit diagnostic and launches real LTspice when run. It is separate from the no-simulator commands above. The historical `run_part3b_live_smoke.py` and `run_part3b_dc_probe.py` retain their diagnostic restrictions and are not normal first-use entry points.

No new real-simulation chain was validated during showcase preparation. See [limitations](limitations.md) before interpreting the results.

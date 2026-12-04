# Limitations and validation scope

## Circuit and research scope

- The prototype targets a fixed teaching LEVEL=1 NMOS common-source amplifier; arbitrary circuit uploads and general topology optimisation are not implemented.
- The generic model and declared external capacitances do not represent a verified fabrication process, PDK or real-device performance.
- Noise, distortion, output swing, PVT and complex-topology behaviour are not established by the included results.
- Missing bandwidth remains null, not zero or infinity. Feasibility and Pareto membership are separate; a saved front does not prove a global optimum.
- MOBO, Gaussian-process acquisition, LLM circuit design and a formal cross-algorithm performance study are not delivered here.

## Saved verification results

| Selected check | Saved result |
|---|---|
| Windows x64 CPython 3.14.7 | 182 passes, 7 skips |
| Windows x64 CPython 3.11.9 | 182 passes, 7 skips |
| Selected desktop Edge checks | 16 passed |

These are historical preparation results for an earlier 189-method selection, **not the current candidate or the complete 19-module regression**. The maintained class selection now declares 206 methods as of 2026-11-19; see [usage](usage.md#offline-tests-without-private-files). Added tests do not inherit earlier pass results. The seven historical skips concern original private experiments or older pages intentionally not bundled; absence of those private inputs is expected and is not a failed measurement or a claim that those checks passed.

A separate **2026-11-19 focused follow-up** recorded 112 passes and 4 expected private-data skips per Python environment across four affected modules, plus five selected desktop Edge checks passed. These newer results do not replace the earlier snapshot, constitute the full 206-method selection or establish a complete regression.

Offline fixtures and mocks validate defined behaviour, not real LTspice execution. This candidate preparation did not validate a new real-simulation chain, independently revalidate RAW physical correctness or certify every failure branch. CPython 3.11.9 offline results do not establish full real LTspice integration or support for every 3.11 release.

## Browser and delivery limits

The demonstration is desktop-oriented. The 16 selected checks cover Grid/Scan/Random navigation, representative analyses, returns, Bode display and packaged/missing evidence behaviour. They do not cover every candidate page or link.

Mobile adaptation was not verified by this preparation. A known 390 x 844 home-page horizontal overflow remains, and the narrow-screen Performance interaction is unverified. Comprehensive Chrome, physical-device, touch and accessibility coverage is also absent.

The offline browser condition was page-level network emulation, not system-wide disconnection. See [usage](usage.md) for optional test prerequisites and the selected test classes.

## Distribution scope

This distribution contains the source code and the approved showcase dataset. The bundled demo manifest records its local preparation state. See [data provenance](data-provenance.md) for the included data and its limitations.

No claim of complete publication readiness, mature product certification or completion of the wider research programme is made.

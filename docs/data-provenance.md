# Data provenance

## Included saved data

The demonstration derives from saved fixed-topology teaching experiments, rather than new simulations made for this showcase. It includes two Phase 2A capacitor configurations with RD/VBIAS scans, one Phase 2B Grid run and two Part 3B Random runs; one Random run is incomplete.

| Saved content | Count |
|---|---:|
| Experiments / records / analysis pages | 5 / 100 / 99 |
| Scan / Grid / Random records | 32 / 64 / 4 |
| AC samples / zero-gain samples | 50,463 / 1,602 |
| Saved Pareto true / false / unknown | 25 / 41 / 34 |
| Packaged / Not Packaged / Source Missing evidence | 162 / 990 / 252 |

The static package has 272 files: 103 HTML pages, 5 datasets, 162 derived netlists, a README and a manifest. RAW/LOG files are not included.

Candidate identities, parameters, measurements, masks, feasibility, saved Pareto states and AC samples were preserved during derivation. Zero gain retains its defined null dB/phase fields. Bandwidth is the saved result; it was not extracted again. Unknown membership is not false.

## Evidence and hashes

The 162 packaged items are derived netlists. The **29 RAW/LOG files** refer specifically to the earlier private delivery package D, `d7b0541298ad28c0d53855bd832fb1a2ffd30681`, identified by the manifest fields `reference_private_delivery_D` and `source_manifest_sha256`. Those 29 previously packaged copies were omitted from this candidate and remain **Not Packaged**, with no open links; they were not relabelled **Source Missing**. This historical subset is not the total current RAW/LOG evidence inventory: the manifest contains 495 such references, comprising 387 Not Packaged and 108 Source Missing. Original experiments and full verification evidence are intentionally not distributed with this showcase.

[package_manifest.json](../demo/static/package_manifest.json) links historical source identities to the packaged derivatives:

- `source_sha256` identifies the historical source; `derived_sha256` identifies an included derivative.
- A file entry's `source_package_entry_sha256` identifies its bytes in the source package; `sha256` identifies the current candidate file.
- Relative historical paths are provenance labels, not links that require a developer's private output directory.

The manifest excludes its own hash. Hashes support byte integrity; they do not establish physical correctness, licensing or authorship. Display datasets do not contain the full original experiments and cannot establish a complete rebuild from their projections.

## Distribution status

The project owner has approved the existing **100 records, 50,463 AC samples and 162 derived netlists** for inclusion in the intended public version. This approval does not include RAW/LOG or private learning, review and verification records.

This distribution does not include a software license. Approval to include the showcase data addresses the data scope only.

The bundled manifest records the scope and permissions at the time the local demo snapshot was packaged. The package verifier checks that snapshot under its original contract. The repository README describes how this copy is distributed. The snapshot's source identities and payload hashes are retained.

See [limitations](limitations.md) for the model and validation boundaries.

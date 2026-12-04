"""Part 3B evaluation infrastructure; historical Phase 2B interfaces stay unchanged."""

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys
import time

from optimization import OBJECTIVES, feasibility, pareto_front
from random_search import BOUNDS, RandomSearch, candidate_key, validate_parameters
from run_common_source import circuit_parameters
from run_common_source_ac import launch
from run_optimization import BudgetExceeded, CAPS, CAP_NOTE, SWEEP, measure_design, write_json
from run_smoke import ROOT
from run_sweeps import parameterize


SCHEMA = "analogopt.part3b.v1"
CHECKPOINTS = (20, 40, 64)
FAILURES = {"simulation_failed", "measurement_failed", "budget_exhausted",
            "interface_failed", "invalid_candidate", "retry_blocked", "interrupted"}


def workspace_path(path):
    path = Path(path).resolve()
    if not path.is_relative_to(ROOT):
        raise ValueError("Part 3B paths must stay inside the project workspace")
    return path


def positive_integer(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(name + " must be a positive integer")


def missing_row(candidate, status, reason):
    return {**candidate, "status": status, "reason": reason, "region": None,
            "dc_validated": False, "ac_validated": False, "diagnostic_only": False,
            "bandwidth_status": "not_measured",
            **dict.fromkeys(OBJECTIVES)}


def observation(row):
    """Mask denotes available finite measurements, independently of rankability."""
    mask = {name: isinstance(row.get(name), (int, float)) and not isinstance(row.get(name), bool)
            and math.isfinite(row[name]) for name in OBJECTIVES}
    return {"values": {name: row.get(name) if mask[name] else None for name in OBJECTIVES},
            "mask": mask, "units": {"gain_magnitude_V_per_V": "V/V", "bandwidth_Hz": "Hz", "power_W": "W"}}


def metric_input(rows):
    front = pareto_front(rows)
    return {"schema": SCHEMA, "objective_order": list(OBJECTIVES), "directions": OBJECTIVES,
            "units": observation({})["units"], "pareto_ids": [r["id"] for r in front],
            "points": [{"id": r["id"], **observation(r)} for r in front],
            "hypervolume": {"status": "pending_protocol_approval", "value": None,
                            "reference_point": None, "normalization": None}}


class LaunchLedger:
    """Compatible with measure_design, but separately bounded and provenance-labelled."""

    def __init__(self, directory, candidate_limit, maximum, executor, evidence_kind):
        positive_integer(candidate_limit, "Candidate limit")
        positive_integer(maximum, "Launch limit")
        if evidence_kind not in ("ltspice", "synthetic_fixture"):
            raise ValueError("Unknown evidence kind")
        self.directory, self.candidate_limit, self.maximum = directory, candidate_limit, maximum
        self.executor, self.evidence_kind, self.attempts = executor, evidence_kind, []

    def totals(self):
        confirmed = sum(a["process_started"] is True for a in self.attempts)
        unknown = sum(a["process_started"] is None for a in self.attempts)
        counts = dict(Counter(a["analysis"] for a in self.attempts))
        live = self.evidence_kind == "ltspice"
        return {"maximum_reserved_attempts": self.maximum, "reserved_attempts": len(self.attempts),
                "by_analysis_reserved": counts, "confirmed_executor_launches": confirmed,
                "unconfirmed_executor_attempts": unknown,
                "actual_spice_process_launches": (None if unknown else confirmed) if live else 0,
                "confirmed_spice_by_analysis": {kind: sum(a["analysis"] == kind and a["process_started"] is True
                                                         for a in self.attempts) if live else 0 for kind in ("dc", "ac")},
                "synthetic_executor_calls": len(self.attempts) if not live else 0,
                "failed_attempts": sum(a["state"] == "failed" for a in self.attempts),
                "executor_elapsed_seconds": sum(a["elapsed_seconds"] for a in self.attempts),
                "executor_seconds_by_analysis": {kind: sum(a["elapsed_seconds"] for a in self.attempts
                                                           if a["analysis"] == kind) for kind in ("dc", "ac")}}

    def save(self):
        write_json(self.directory / "launch_ledger.json",
                   {"evidence_kind": self.evidence_kind, "totals": self.totals(), "attempts": self.attempts})

    def execute(self, scope, point_id, analysis, executable, directory, text, timeout, original):
        if scope != "candidate" or analysis not in ("dc", "ac"):
            raise ValueError("This release has candidate DC/AC slots only; no unbudgeted controls")
        if analysis == "ac" and not any(a["point_id"] == point_id and a["analysis"] == "dc"
                                        and a["state"] == "completed" for a in self.attempts):
            raise ValueError("AC requires a completed DC executor stage for this candidate")
        if any(a["point_id"] == point_id and a["analysis"] == analysis for a in self.attempts):
            raise BudgetExceeded("Simulator retries are disabled")
        if len(self.attempts) >= self.maximum or sum(a["analysis"] == analysis for a in self.attempts) >= self.candidate_limit:
            raise BudgetExceeded("Part 3B launch budget exhausted")
        directory = workspace_path(directory)
        relative = directory.relative_to(self.directory)
        attempt = {"attempt_id": len(self.attempts) + 1, "scope": scope, "point_id": point_id,
                   "analysis": analysis, "state": "running", "process_started": None,
                   "return_code": None, "failure": None, "elapsed_seconds": 0.0,
                   "execution_path": (relative / "execution.json").as_posix()}
        self.attempts.append(attempt)
        self.save()  # Persist reservation before invoking any executor.
        started = time.perf_counter()
        try:
            raw = self.executor(executable, directory, text, timeout, original)
            attempt["state"] = "completed"
            return raw, attempt
        except BaseException as error:
            attempt.update(state="failed", failure=type(error).__name__ + ": " + str(error))
            raise
        finally:
            attempt["elapsed_seconds"] = time.perf_counter() - started
            metadata_path = directory / "execution.json"
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                code = metadata.get("return_code")
                # Historical metadata has only a return code. New lifecycle evidence
                # can confirm start independently of a successful wait/exit code.
                if "process_started" in metadata:
                    launched = metadata["process_started"]
                    if launched is not None and type(launched) is not bool:
                        raise ValueError("Invalid process_started evidence")
                    if code is not None and (type(code) is not int or launched is not True):
                        raise ValueError("Inconsistent process/return-code evidence")
                else:
                    if type(code) is not int:
                        raise ValueError("Execution record has no integer return code")
                    launched = True
                attempt.update(process_started=launched, return_code=code,
                               simulator_failure=metadata.get("failure"))
                if launched is not True or code != 0 or metadata.get("failure"):
                    attempt.update(state="failed", failure=metadata.get("failure") or "Nonzero simulator exit")
            except (OSError, ValueError, TypeError) as error:
                attempt.update(state="failed", failure=attempt["failure"] or
                               "Execution metadata unavailable: " + str(error))
            self.save()


class SpiceEvaluator:
    """Prepared live adapter; no discovery, startup settings reads or launches on import."""

    def __init__(self, executable, original, timeout=60, executor=None, evidence_kind="ltspice"):
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Timeout must be finite and positive")
        if executor is not None and evidence_kind != "synthetic_fixture":
            raise ValueError("Injected executors must be labelled synthetic_fixture")
        self.executable, self.original, self.timeout = executable, original, timeout
        self.executor = launch if executor is None else executor
        self.evidence_kind = evidence_kind
        self.path = ROOT / "circuits/common_source_op.cir"
        self.parameters = circuit_parameters(self.path)
        self.source = self.path.read_text(encoding="utf-8")

    def evaluate(self, candidate, budget, root):
        overrides = {"RD": candidate["RD_ohm"], "VBIAS": candidate["VBIAS_V"]}
        return measure_design(root, candidate, parameterize(self.source, overrides),
                              dict(self.parameters, **overrides), budget, self.executable,
                              self.original, self.timeout, diagnostic_ac=False)


class Experiment:
    """Every submit reserves one evaluation, including duplicates, invalid input and blocked retries."""

    def __init__(self, directory, evaluator, candidate_limit=64, launch_limit=None, seed=None):
        positive_integer(candidate_limit, "Candidate limit")
        if candidate_limit > 64:
            raise ValueError("This release supports at most 64 candidate evaluations")
        maximum = 2 * candidate_limit if launch_limit is None else launch_limit
        positive_integer(maximum, "Launch limit")
        if maximum > 2 * candidate_limit:
            raise ValueError("Candidate-only launch limit cannot exceed twice the evaluation limit")
        if evaluator.evidence_kind not in ("ltspice", "synthetic_fixture"):
            raise ValueError("Unknown evaluator evidence kind")
        self.root = workspace_path(directory)
        self.root.mkdir()  # Refuse existing directories; never overwrite an experiment.
        self.limit, self.evaluator, self.records, self.seen = candidate_limit, evaluator, [], {}
        self.budget = LaunchLedger(self.root, candidate_limit, maximum, evaluator.executor, evaluator.evidence_kind)
        self.started = time.perf_counter()
        self.sampling_seconds = 0.0
        source_names = ("benchmark.py", "random_search.py", "run_random_search.py", "run_optimization.py",
                        "optimization.py", "run_sweeps.py", "run_common_source.py", "run_common_source_ac.py",
                        "ac_analysis.py", "run_smoke.py")
        sources = [ROOT / "scripts" / name for name in source_names] + [ROOT / "circuits/common_source_op.cir"]
        self.manifest = {"schema": SCHEMA,
                         "method": "uniform_random_continuous" if seed is not None else "candidate_evaluation",
                         "seed": seed, "bounds": BOUNDS,
                         "sampling": "Independent linear-uniform; no baseline or warm start" if seed is not None
                                     else "Explicit external submissions; no search policy claimed",
                         "candidate_limit": candidate_limit, "launch_limit": maximum, "checkpoints": CHECKPOINTS,
                         "counting": "Every submitted candidate costs one slot, including duplicates and blocked retries",
                         "simulator_retries": 0, "automatic_duplicate_replacements": 0,
                         "control_launches": 0, "evidence_kind": evaluator.evidence_kind,
                         "capacitances_F": CAPS, "capacitance_note": CAP_NOTE, "sweep": SWEEP,
                         "python": sys.version, "python_executable": sys.executable,
                         "platform": {"sys_platform": sys.platform,
                                      "windows_version": list(sys.getwindowsversion()) if hasattr(sys, "getwindowsversion") else None,
                                      "pointer_bits": 64 if sys.maxsize > 2**32 else 32},
                         "created_UTC": datetime.now(timezone.utc).isoformat(),
                         "source_sha256": {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                                           for p in sources},
                         "hypervolume_status": "pending_protocol_approval"}
        write_json(self.root / "manifest.json", self.manifest)
        self.budget.save()
        self.save()

    def save(self):
        rows = [r["row"] for r in self.records]
        write_json(self.root / "evaluations.json", {"schema": SCHEMA, "records": self.records})
        write_json(self.root / "metrics_input.json", metric_input(rows))
        write_json(self.root / "summary.json", {
            "schema": SCHEMA, "evidence_kind": self.evaluator.evidence_kind,
            "candidate_evaluations": len(self.records), "unique_parameter_submissions": len(self.seen),
            "candidate_limit": self.limit, "counts": dict(Counter(r["row"]["status"] for r in self.records)),
            "completed": len(self.records) == self.limit and not any(r["row"]["status"] in FAILURES | {"pending"} for r in self.records),
            "feasible_count": sum(r.get("optimization_feasible", False) for r in rows),
            "budget": self.budget.totals(), "sampling_seconds": self.sampling_seconds,
            "evaluation_elapsed_seconds": sum(r["elapsed_seconds"] for r in self.records),
            "wall_seconds": time.perf_counter() - self.started,
            "checkpoints": {str(n): {"status": "available", "metrics": metric_input(rows[:n])}
                            if len(rows) >= n and not any(r["status"] in FAILURES | {"pending"} for r in rows[:n])
                            else {"status": "unavailable"} for n in CHECKPOINTS}})

    def submit(self, parameters, retry_of=None):
        if len(self.records) >= self.limit:
            raise BudgetExceeded("Candidate budget exhausted; submission was not accepted")
        candidate = {"id": "candidate_{:03d}".format(len(self.records)),
                     **dict.fromkeys(BOUNDS)}
        record = {"evaluation_index": len(self.records) + 1, "candidate": candidate,
                  "submitted_parameters": {k: v if isinstance(v, (str, bool, int, float))
                                           and (not isinstance(v, float) or math.isfinite(v)) else repr(v)
                                           for k, v in parameters.items()} if isinstance(parameters, dict)
                                           else {"unparsed_input": repr(parameters)},
                  "retry_of": retry_of, "duplicate_of": None, "elapsed_seconds": 0.0,
                  "row": missing_row(candidate, "pending", "Evaluation reserved")}
        self.records.append(record)
        self.save()  # Charge candidate slot before validation or simulator activity.
        started = time.perf_counter()
        interruption = None
        validated = False
        try:
            checked = validate_parameters(parameters)
            validated = True
            candidate.update(checked)
            key = candidate_key(checked)
            if retry_of is not None:
                row = missing_row(candidate, "retry_blocked", "Retries disabled; submission charged, no SPICE")
            elif key in self.seen:
                record["duplicate_of"] = self.seen[key]
                row = missing_row(candidate, "duplicate", "Duplicate charged; no SPICE or cached objectives")
            else:
                self.seen[key] = candidate["id"]
                row = self.evaluator.evaluate(candidate.copy(), self.budget, self.root)
                if any(row.get(k) != v for k, v in candidate.items()):
                    raise RuntimeError("Evaluator changed candidate identity")
                if row.get("status") not in {"valid", "invalid_region", "simulation_failed", "measurement_failed", "budget_exhausted"}:
                    raise RuntimeError("Evaluator returned an unsupported status")
                for name in OBJECTIVES:
                    value = row.get(name)
                    if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                                              or not math.isfinite(value)):
                        raise RuntimeError("Evaluator returned a nonfinite/non-numeric objective: " + name)
                if row.get("status") == "valid":
                    stages = [a for a in self.budget.attempts if a["point_id"] == candidate["id"]]
                    if ({a["analysis"] for a in stages} != {"dc", "ac"}
                            or any(a["state"] != "completed" or a["process_started"] is not True
                                   or a["return_code"] != 0 or a.get("failure") for a in stages)):
                        raise RuntimeError("Valid result lacks completed DC/AC execution evidence")
                json.dumps(row, allow_nan=False)
        except ValueError as error:
            row = missing_row(candidate, "interface_failed" if validated else "invalid_candidate", str(error))
        except Exception as error:
            row = missing_row(candidate, "interface_failed", type(error).__name__ + ": " + str(error))
        except BaseException as error:
            row = missing_row(candidate, "interrupted", type(error).__name__)
            interruption = error
        row.update(feasibility(row))
        record.update(row=row, observation=observation(row), elapsed_seconds=time.perf_counter() - started)
        self.save()
        if interruption is not None:
            raise interruption
        return record


def run_random(directory, evaluator, seed=0, candidate_limit=64, launch_limit=None):
    policy = RandomSearch(seed)
    experiment = Experiment(directory, evaluator, candidate_limit, launch_limit, seed)
    for _ in range(candidate_limit):
        started = time.perf_counter()
        parameters = policy.propose()
        experiment.sampling_seconds += time.perf_counter() - started
        record = experiment.submit(parameters)
        write_json(experiment.root / "random_state.json", policy.state())
        if record["row"]["status"] in FAILURES:
            break
    experiment.save()
    return experiment


def replay(directory):
    """Read-only reproduction of proposals, masks, eligibility, fronts and ledgers; no SPICE."""
    root = workspace_path(directory)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest["schema"] != SCHEMA:
        raise ValueError("Unsupported experiment schema")
    if (manifest["method"] != "uniform_random_continuous" or manifest["bounds"] != json.loads(json.dumps(BOUNDS))
            or manifest["hypervolume_status"] != "pending_protocol_approval"):
        raise ValueError("Recorded protocol differs from this release")
    records = json.loads((root / "evaluations.json").read_text(encoding="utf-8"))["records"]
    summary = json.loads((root / "summary.json").read_text(encoding="utf-8"))
    if len(records) != summary["candidate_evaluations"] or len(records) > manifest["candidate_limit"]:
        raise ValueError("Evaluation count mismatch")
    policy = RandomSearch(manifest["seed"])
    seen = {}
    for i, record in enumerate(records):
        if record["evaluation_index"] != i + 1 or record["submitted_parameters"] != policy.propose():
            raise ValueError("Recorded random proposal disagrees with seed/history")
        row = record["row"]
        key = candidate_key(record["submitted_parameters"])
        duplicate_of = seen.get(key)
        if record["retry_of"] is not None or record["duplicate_of"] != duplicate_of:
            raise ValueError("Recorded retry/duplicate decision mismatch")
        if duplicate_of is not None and row["status"] != "duplicate":
            raise ValueError("Duplicate was evaluated as a fresh observation")
        if duplicate_of is None:
            seen[key] = row["id"]
        if row["id"] != "candidate_{:03d}".format(i) or any(row.get(k) != record["submitted_parameters"][k] for k in BOUNDS):
            raise ValueError("Recorded candidate identity mismatch")
        if observation(row) != record["observation"] or feasibility(row) != {k: row[k] for k in ("optimization_feasible", "exclusion_reasons", "objectives")}:
            raise ValueError("Recorded mask/eligibility mismatch")
    metrics = metric_input([r["row"] for r in records])
    if metrics != json.loads((root / "metrics_input.json").read_text(encoding="utf-8")):
        raise ValueError("Metric input/Pareto mismatch")
    completed = len(records) == manifest["candidate_limit"] and not any(r["row"]["status"] in FAILURES | {"pending"} for r in records)
    if (summary["completed"] != completed or summary["counts"] != dict(Counter(r["row"]["status"] for r in records))
            or summary["feasible_count"] != sum(r["row"]["optimization_feasible"] for r in records)
            or summary["unique_parameter_submissions"] != len(seen)
            or summary["candidate_limit"] != manifest["candidate_limit"]
            or summary["evidence_kind"] != manifest["evidence_kind"]):
        raise ValueError("Run summary disagrees with recorded evaluations")
    state_path = root / "random_state.json"
    if state_path.is_file() and json.loads(state_path.read_text(encoding="utf-8")) != json.loads(json.dumps(policy.state())):
        raise ValueError("Saved random state disagrees with proposal history")
    ledger = json.loads((root / "launch_ledger.json").read_text(encoding="utf-8"))
    if ledger["totals"] != summary["budget"] or len(ledger["attempts"]) > manifest["launch_limit"]:
        raise ValueError("Launch ledger mismatch")
    reconstructed = object.__new__(LaunchLedger)
    reconstructed.attempts, reconstructed.evidence_kind = ledger["attempts"], manifest["evidence_kind"]
    reconstructed.maximum = manifest["launch_limit"]
    if reconstructed.totals() != ledger["totals"] or ledger["evidence_kind"] != manifest["evidence_kind"]:
        raise ValueError("Launch totals do not match individual attempts")
    keys = set()
    for index, attempt in enumerate(ledger["attempts"], 1):
        key = (attempt["point_id"], attempt["analysis"])
        allowed_ids = {r["candidate"]["id"] for r in records}
        if (key in keys or attempt["attempt_id"] != index or attempt["scope"] != "candidate"
                or attempt["point_id"] not in allowed_ids or attempt["analysis"] not in ("dc", "ac")):
            raise ValueError("Invalid or repeated launch identity")
        folder = "op" if attempt["analysis"] == "dc" else "ac"
        if attempt["execution_path"] != attempt["point_id"] + "/" + folder + "/execution.json":
            raise ValueError("Invalid execution metadata path")
        keys.add(key)
    if any(sum(a["analysis"] == kind for a in ledger["attempts"]) > manifest["candidate_limit"] for kind in ("dc", "ac")):
        raise ValueError("Per-analysis launch cap exceeded")
    for n in CHECKPOINTS:
        expected = {"status": "available", "metrics": metric_input([r["row"] for r in records[:n]])} if (
            len(records) >= n and not any(r["row"]["status"] in FAILURES | {"pending"} for r in records[:n])) else {"status": "unavailable"}
        if summary["checkpoints"][str(n)] != expected:
            raise ValueError("Checkpoint metric mismatch")
    for record in records:
        if record["row"]["status"] == "valid":
            stages = [a for a in ledger["attempts"] if a["point_id"] == record["row"]["id"]]
            if ({a["analysis"] for a in stages} != {"dc", "ac"}
                    or any(a["state"] != "completed" or a["process_started"] is not True
                           or a["return_code"] != 0 or a.get("failure") for a in stages)):
                raise ValueError("Valid recorded result lacks completed DC/AC evidence")
    return {"schema": SCHEMA, "recorded_candidates": len(records), "matches_saved": True,
            "completed": summary["completed"], "evidence_kind": manifest["evidence_kind"],
            "hypervolume_status": "pending_protocol_approval"}

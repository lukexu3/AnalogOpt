"""Part 3B CLI: safe plan/replay defaults; explicitly confirmed, bounded live runs."""

import argparse
import json
import math
import os
from pathlib import Path
import sys

from benchmark import CHECKPOINTS, SpiceEvaluator, replay, run_random
from random_search import BOUNDS, DEFAULT_SEEDS, RandomSearch
from run_smoke import ROOT, find_ltspice, startup_settings


LIVE_CONFIRMATION = "RUN-LTSPICE"


def plan(seeds=DEFAULT_SEEDS, count=64):
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 64:
        raise ValueError("Count must be an integer between 1 and 64")
    if not seeds or len(set(seeds)) != len(seeds):
        raise ValueError("Seeds must be nonempty and unique")
    runs = []
    for seed in seeds:
        policy = RandomSearch(seed)
        runs.append({"seed": seed, "candidates": [policy.propose() for _ in range(count)]})
    return {"schema": "analogopt.part3b.plan.v1", "status": "plan_only_not_simulated",
            "python": sys.version, "random_engine": "python.random.Random",
            "method": "uniform_random_continuous", "bounds": BOUNDS,
            "candidate_limit_per_run": count, "maximum_candidate_launches_per_run": 2 * count,
            "control_launches": 0, "checkpoints": [n for n in CHECKPOINTS if n <= count],
            "sampling": "IID linear-uniform, no forced baseline or warm start",
            "duplicate_policy": "Submitted duplicates consume a slot; no SPICE, cache, or free replacements",
            "retry_policy": "Disabled; submitted retry requests consume a slot without SPICE",
            "hypervolume": "Not computed; reference and normalization require approval",
            "live_execution": "Separate --execute mode requires explicit budgets, paths, seed and --confirm-live RUN-LTSPICE",
            "runs": runs}


def live_options(parser, args):
    """Validate every safety gate before configuration reads, directory creation or execution."""
    required = ("seed", "count", "max_launches", "ltspice", "output", "confirm_live")
    missing = ["--" + name.replace("_", "-") for name in required if getattr(args, name) is None]
    if missing:
        parser.error("Live mode requires explicit " + ", ".join(missing))
    if args.seeds is not None:
        parser.error("Live mode accepts one --seed, not plan-mode --seeds")
    if args.confirm_live != LIVE_CONFIRMATION:
        parser.error("Live execution requires --confirm-live " + LIVE_CONFIRMATION)
    if args.seed < 0 or not 1 <= args.count <= 64:
        parser.error("Live seed must be nonnegative and count must be 1..64")
    if not 1 <= args.max_launches <= 2 * args.count:
        parser.error("Live launch cap must be 1..2*count; no hidden control launches")
    timeout = 60.0 if args.timeout is None else args.timeout
    if not math.isfinite(timeout) or timeout <= 0:
        parser.error("Timeout must be finite and positive")
    output = Path(args.output).resolve()
    output_root = (ROOT / "outputs").resolve()
    if output == output_root or not output.is_relative_to(output_root):
        parser.error("Live output must be a new directory below workspace outputs")
    if output.exists() or not output.parent.is_dir():
        parser.error("Live output must not exist; its parent directory must already exist")
    return output, timeout


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--execute", action="store_true", help="Explicit live execution; requires separate approval")
    mode.add_argument("--replay", help="Existing Part 3B directory inside the workspace")
    parser.add_argument("--seeds", type=int, nargs="+", help="Plan only; default 0..9")
    parser.add_argument("--count", type=int, help="Plan default 64; mandatory explicit live budget")
    parser.add_argument("--seed", type=int, help="One explicit seed for live execution")
    parser.add_argument("--max-launches", type=int)
    parser.add_argument("--ltspice", help="Explicit installed executable path for live mode")
    parser.add_argument("--output", help="New experiment directory below workspace outputs")
    parser.add_argument("--timeout", type=float, help="Live per-launch seconds, default 60; no retries")
    parser.add_argument("--confirm-live", help="Type RUN-LTSPICE to acknowledge real process execution")
    args = parser.parse_args(argv)
    if args.execute:
        output, timeout = live_options(parser, args)
    elif any(getattr(args, name) is not None for name in
             ("seed", "max_launches", "ltspice", "output", "timeout", "confirm_live")):
        parser.error("Live-only options require --execute; nothing was launched")
    if args.replay and (args.seeds is not None or args.count is not None):
        parser.error("Replay cannot be combined with candidate planning options")
    try:
        if args.execute:
            if sys.platform != "win32":
                raise ValueError("Live LTspice requires Windows")
            if "sandbox." in os.environ.get("LOCALAPPDATA", "").lower():
                raise ValueError("Use ordinary Windows PowerShell; detected redirected sandbox LOCALAPPDATA")
            executable = find_ltspice(args.ltspice)
            original = startup_settings()
            evaluator = SpiceEvaluator(executable, original, timeout=timeout)
            print("Live output: " + str(output), flush=True)
            print("Candidate cap: {}; LTspice launch cap: {}; seed: {}; retries: 0".format(
                args.count, args.max_launches, args.seed), flush=True)
            experiment = run_random(output, evaluator, seed=args.seed, candidate_limit=args.count,
                                    launch_limit=args.max_launches)
            summary = json.loads((experiment.root / "summary.json").read_text(encoding="utf-8"))
            # Separate supplement: preserve the existing experiment and replay schemas.
            context = {"mode": "live", "confirmation": LIVE_CONFIRMATION,
                       "evidence_kind": evaluator.evidence_kind,
                       "ltspice_executable": str(executable), "python_executable": sys.executable,
                       "candidate_limit": args.count, "launch_limit": args.max_launches,
                       "seed": args.seed, "timeout_seconds": timeout, "output": str(output),
                       "LOCALAPPDATA": os.environ.get("LOCALAPPDATA"),
                       "environment_overrides": {}, "control_launches": 0,
                       "completed": summary["completed"]}
            with (experiment.root / "cli_execution.json").open("x", encoding="utf-8") as handle:
                json.dump(context, handle, indent=2, allow_nan=False)
                handle.write("\n")
            result = {"output": str(output), "summary": summary,
                      "notice": "Completion is not engineering acceptance or proof of feasible solutions"}
            print(json.dumps(result, indent=2, allow_nan=False))
            return 0 if summary["completed"] else 1
        result = replay(args.replay) if args.replay else plan(
            list(DEFAULT_SEEDS) if args.seeds is None else args.seeds,
            64 if args.count is None else args.count)
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        print("ERROR: " + str(error), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted; inspect the recorded experiment. No retry or resume was attempted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())

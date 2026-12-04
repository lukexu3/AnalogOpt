"""Part 3B continuous uniform sampling. No SPICE, GP or acquisition functions."""

import math
import random


BOUNDS = {"RD_ohm": (500.0, 10000.0), "VBIAS_V": (0.8, 3.0)}
DEFAULT_SEEDS = tuple(range(10))


def validate_parameters(parameters):
    if not isinstance(parameters, dict) or set(parameters) != set(BOUNDS):
        raise ValueError("Exactly RD_ohm and VBIAS_V are required")
    result = {}
    for name, (lower, upper) in BOUNDS.items():
        value = parameters[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(name + " must be a finite numeric value")
        if not lower <= value <= upper:
            raise ValueError(name + " outside the declared continuous domain")
        result[name] = float(value)
    return result


def candidate_key(parameters):
    """Identity at the same .17g precision used by the existing netlist writer."""
    checked = validate_parameters(parameters)
    return tuple(format(checked[name], ".17g") for name in BOUNDS)


class RandomSearch:
    """Dedicated PRNG; all points are IID uniform, with no forced baseline/warm start."""

    def __init__(self, seed):
        if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
            raise ValueError("Seed must be a nonnegative integer")
        self.seed = seed
        self.rng = random.Random(seed)
        self.proposals = 0

    def propose(self):
        self.proposals += 1
        return {name: low + (high - low) * self.rng.random()
                for name, (low, high) in BOUNDS.items()}

    def state(self):
        return {"seed": self.seed, "proposals": self.proposals,
                "engine": "python.random.Random", "rng_state": self.rng.getstate()}

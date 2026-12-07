"""Compare speed and deceleration with a phase-warp limit of three samples."""
from hashlib import sha256
import json
import math
from statistics import median

from core.errors import DomainError

RADIUS = 3


def channels(speeds):
    return [(value, value - following) for value, following in zip(speeds, speeds[1:])]


def distance(one, two):
    if abs(len(one) - len(two)) > RADIUS:
        return math.inf
    previous = {0: (0.0, 0)}
    for i, (v, loss) in enumerate(one, 1):
        current = {}
        for j in range(max(1, i - RADIUS), min(len(two), i + RADIUS) + 1):
            other, other_loss = two[j - 1]
            penalty = math.hypot((v - other) / 0.30, (loss - other_loss) / 0.12)
            best = min(
                previous.get(j - 1, (math.inf, 0)),
                previous.get(j, (math.inf, 0)),
                current.get(j - 1, (math.inf, 0)),
            )
            current[j] = (best[0] + penalty, best[1] + 1)
        previous = current
    cost, length = previous.get(len(two), (math.inf, 1))
    return cost / length


def compare(data, references):
    relevant = [row for row in references if abs(len(row["speed_ms"]) - len(data)) <= RADIUS]
    if len(relevant) < 4:
        raise DomainError(409, "Four matched clean-ice reference traces are required for this set and cadence")
    series = [channels(ref["speed_ms"]) for ref in relevant]
    baseline = [min(distance(trajectory, other) for j, other in enumerate(series) if i != j)
                for i, trajectory in enumerate(series)]
    finite = [value for value in baseline if math.isfinite(value)]
    if len(finite) < 4:
        raise DomainError(409, "Clean-ice references do not have comparable trace lengths")
    limit = max(0.24, median(finite) * 2.8)
    observed = channels(data)
    distance_value, best = min((distance(observed, series[i]), ref["ref"]) for i, ref in enumerate(relevant))
    digest = sha256(json.dumps(relevant, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"best_reference": best, "distance": round(distance_value, 6), "pass_limit": round(limit, 6),
            "passed": distance_value <= limit, "samples": len(series), "training_digest": digest}

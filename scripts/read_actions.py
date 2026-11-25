#!/usr/bin/env python3
"""Calibrate on the verified graph, then decode an independent continuous cue sequence."""
import argparse
import json
from pathlib import Path

import numpy as np

from malecns_lab.exhibit.actions import ACTIVE, INTENTS, ExhibitBrain, Readout


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--reference", type=Path, default=Path("data/malecns_v2/full_reference.npz"))
    p.add_argument("--output", type=Path, required=True, help="new brain evidence JSON")
    p.add_argument("--cues", nargs="+", choices=tuple(INTENTS),
                   default=["forward", "left", "right", "wave", "idle"])
    p.add_argument("--seed", type=int, default=9000)
    args = p.parse_args()
    training = (137, 271, 409)
    if args.seed < 0 or args.seed in training or args.output.exists():
        p.error("use an independent nonnegative seed and a new output")
    brain = ExhibitBrain(args.reference, args.seed)
    readout = Readout.calibrate(brain, training)
    brain.net.reset()
    brain.net.rng = np.random.default_rng(args.seed)
    results = []
    for cue in args.cues:
        # Cues change in ONE continuing simulation (no reset or label-dependent washout).
        windows, activity = brain.observe(cue)
        decision, details = readout.classify(windows)
        results.append(dict(request=cue, decoded=decision, intent=INTENTS[decision],
                            activity=activity, **details))
        print(f"{cue} -> {decision}; {details['window_votes']}", flush=True)
    passed = all(r["request"] == r["decoded"] for r in results)
    report = dict(schema="malecns-x2.brain-actions.v1", source_id=brain.source_id,
                  graph_sha256=brain.graph_hash, neurons=brain.net.n, connections=brain.net.W.nnz,
                  calibration_seeds=training, trial_seed=args.seed, cosine_order=ACTIVE,
                  readout="two successive L1/L2 signed-current windows", results=results,
                  simulation_dispatched=False, all_matched=passed)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

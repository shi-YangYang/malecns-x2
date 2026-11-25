"""Brain-only action decisions. No ROS, robot, button labels or I/O in the decoder."""
from __future__ import annotations

from dataclasses import dataclass
import numpy as np

from ..brain.lif import LIFNetwork
from ..brain.reference import load_reference

# Left/right are parameter values of the same turn intent. ROS positive yaw is left.
INTENTS = {
    "forward": ("advance", 1), "left": ("turn", 1),
    "right": ("turn", -1), "wave": ("wave", 1), "idle": ("hold", 0),
}
ACTIVE = tuple(name for name in INTENTS if name != "idle")


class ExhibitBrain:
    def __init__(self, reference, seed):
        graph = load_reference(reference)
        left, right = (graph.group("R16_" + side) for side in ("L", "R"))
        self.sensors = np.sort(np.concatenate([left, right]))
        # These are engineered visual stimuli, not innate biological action codes.
        pattern = np.random.default_rng(984).permutation(self.sensors)[::2]
        self.cues = dict(forward=self.sensors, left=left, right=right,
                         wave=np.sort(pattern), idle=self.sensors[:0])
        self.read_cells = np.flatnonzero(np.isin(graph.types, ["L1", "L2"]))
        if not len(left) or not len(right) or not len(self.read_cells) or np.intersect1d(
                self.read_cells, self.sensors).size:
            raise ValueError("Need bilateral R1-R6 inputs and separate L1/L2 readout cells")
        self.ids = graph.body_ids
        self.display_groups = np.zeros(len(self.ids), dtype=np.uint8)
        self.display_groups[left], self.display_groups[right] = 1, 2
        sides = graph.annotations["somaSide"][self.read_cells]
        self.lamina_masks = [sides == side for side in ("L", "R")]
        for number, mask in enumerate(self.lamina_masks, 3):
            self.display_groups[self.read_cells[mask]] = number
        self.source_id = graph.meta["source_id"]
        self.graph_hash = graph.meta["provenance"]["graph_sha256"]
        self.net = LIFNetwork(graph.weights, seed=seed)

    def observe(self, cue, *, on_frame=None, cancelled=None):
        """Apply a visual cue; measure two successive windows without resetting the network."""
        self.net.set_input(self.cues[cue], 300.)
        features, trace = [], []
        names = ("R16_L", "R16_R", "L1L2_L", "L1L2_R")
        # 15 ms startup, then two 30 ms means of downstream current (not spike Hz).
        for duration, collect in ((15, False), (30, True), (30, True)):
            steps = round(duration / self.net.p.dt)
            current = np.zeros(len(self.read_cells))
            n_spikes, sample = 0, []
            counts, currents, points = np.zeros(5, dtype=np.int64), np.zeros(2), []
            for i in range(steps):
                if cancelled is not None and cancelled():
                    raise InterruptedError("stimulus cancelled")
                fired = self.net.step()
                measured = self.net.g[self.read_cells]
                current += measured
                n_spikes += len(fired)
                if len(fired) and i % 5 == 0 and len(sample) < 4:
                    sample.append([self.net.t_ms, int(self.ids[fired[len(fired)//2]])])
                if on_frame is not None:
                    counts += np.bincount(self.display_groups[fired], minlength=5)
                    currents += [measured[mask].mean() for mask in self.lamina_masks]
                    if len(fired) and i % 3 == 0:
                        points.extend([self.net.t_ms, int(self.ids[cell])]
                                      for cell in fired[::max(1, len(fired)//6)][:6])
                    if (i+1) % 10 == 0 or i+1 == steps:
                        length = i % 10 + 1
                        on_frame(dict(graph_sha256=self.graph_hash, end_ms=self.net.t_ms,
                                      span_ms=length*self.net.p.dt, spikes=int(counts.sum()),
                                      group_spikes=dict(zip(names, counts[1:].tolist())),
                                      group_current=dict(zip(names[2:], (currents/length).tolist())),
                                      sample_time_ms_body_id=points))
                        counts.fill(0); currents.fill(0); points = []
            current /= steps
            if collect:
                features.append(current)
            trace.append(dict(end_ms=self.net.t_ms, spikes=n_spikes, sample_time_ms_body_id=sample,
                              mean_lamina_current=float(current.mean())))
        return np.array(features), trace


@dataclass
class Readout:
    """Templates contain only post-synaptic activity. Out-of-range or ambiguous -> hold."""
    templates: np.ndarray

    def classify(self, windows):
        refs = self.templates
        norms = np.linalg.norm(refs, axis=1)
        votes, scores = [], []
        for window in windows:
            norm = np.linalg.norm(window)
            if not np.isfinite(norm) or norm <= 1e-8:
                votes.append("idle")
                scores.append(None)
                continue
            similarities = (refs @ window) / (norms * norm)
            order = np.argsort(similarities)
            top, other = order[-1], order[-2]
            ok = (similarities[top] >= .82 and similarities[top] - similarities[other] >= .035
                  and .55 <= norm / norms[top] <= 1.65)
            votes.append(ACTIVE[top] if ok else "idle")
            scores.append([round(float(n), 4) for n in similarities])
        name = votes[0] if len(votes) == 2 and votes[0] == votes[1] else "idle"
        return name, dict(window_votes=votes, cosine=scores)

    @classmethod
    def calibrate(cls, brain, seeds):
        templates = []
        for cue in ACTIVE:
            measurements = []
            for seed in seeds:
                brain.net.reset()
                brain.net.rng = np.random.default_rng(seed)
                measurements.extend(brain.observe(cue)[0])
            templates.append(np.mean(measurements, axis=0))
        templates = np.array(templates)
        if not np.isfinite(templates).all() or (np.linalg.norm(templates, axis=1) <= 1e-8).any():
            raise RuntimeError("No usable downstream signal; refusing to dispatch")
        return cls(templates)

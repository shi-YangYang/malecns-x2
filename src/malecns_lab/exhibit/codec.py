"""Framed temporal code for the exhibit. Encoding is engineered, not innate.

The four active stimulus patterns share one calibrated L1/L2 readout. A
request specifies what enters the sensory cells; only independent downstream
votes can reconstruct a word. This module is also used in the isolated
simulator for checking receipts, so it deliberately needs no model libraries.
"""
from __future__ import annotations

import math


_ALPHABET = {"F": "forward", "L": "left", "R": "right", "W": "wave", "I": "idle"}
# Stable codes, not assigned from the order of a UI list or SDK enum. The five
# original cues keep their single 75 ms symbol. The last symbol distinguishes
# left/right/both where a gesture is offered for different arms.
_WORDS = {
    "forward": "F", "left": "L", "right": "R", "wave": "W", "idle": "I",
    "backward": "LR",  # A complete two-symbol frame, never silence or a sign flip on F.
    # Dedicated framed words: a chord must decode as a whole, not as two queued moves.
    "forward_left": "FL", "forward_right": "FR", "backward_left": "RL", "backward_right": "RR",
    # Separate manual-only words; never reuse a preset or drive chord.
    "dance_happy": "WFF", "dance_happy_video": "WFL", "dance_charleston": "WFR",
    "dance_fan": "WFW", "dance_niuniu": "WLF",
    "preset_1001_1": "FFL", "preset_1001_2": "FFR",  # raise arm
    "preset_1002_1": "WWL",                         # left wave; 'wave' is right
    "preset_1003_1": "FLL", "preset_1003_2": "FLR",  # handshake
    "preset_1004_1": "FRL", "preset_1004_2": "FRR",  # blow kiss
    "preset_1007_1": "FWL", "preset_1007_2": "FWR", "preset_1007_3": "FWF",
    "preset_1008_1": "LFL", "preset_1008_2": "LFR",  # high five
    "preset_1010_1": "LLL", "preset_1010_2": "LLR", "preset_1010_3": "LLF",
    "preset_1011_1": "LRL", "preset_1011_2": "LRR",  # wave across chest
    "preset_1013_1": "LWL", "preset_1013_2": "LWR",  # salute
    "preset_3001_11": "RFF", "preset_3007_11": "RFL", "preset_3008_11": "RFR",
    "preset_3009_11": "RFW", "preset_3011_11": "RLF", "preset_3017_11": "RLL",
    "preset_3024_11": "RLR", "preset_3025_11": "RLW", "preset_3031_11": "RRF",
}
_SYMBOLS = {key: tuple(_ALPHABET[c] for c in word) for key, word in _WORDS.items()}
_READ = {word: key for key, word in _SYMBOLS.items()}
if len(_READ) != len(_WORDS):
    raise ValueError("Ambiguous temporal action code")

# Both windows must be demonstrably quiet. The classifier also uses 'idle'
# for abstentions, including spatially ambiguous but strong currents.
IDLE_NORM_LIMIT = 0.08  # fraction of the weakest calibrated active template


def symbols_for(key):
    """The immutable stimulus sequence for this public action key."""
    return _SYMBOLS[key]


def _quiet_norms(windows, templates):
    if len(windows) != 2 or not len(templates):
        return None
    width = len(templates[0])
    if not width or any(len(v) != width for v in (*windows, *templates)):
        return None
    references = [math.hypot(*v) for v in templates]
    if any(not math.isfinite(n) or n <= 0 for n in references):
        return None
    norms = [math.hypot(*v) / min(references) for v in windows]
    return norms if all(map(math.isfinite, norms)) else None


def observe_action(brain, decoder, cue, *, on_frame=None, cancelled=None):
    """Observe one framed word with continuous brain state (no resets or retries).

    Returns the action reconstructed from *measured* symbols (or None),
    per-segment votes and a flat activity trace. Before dispatch, the caller
    must also compare the decoded action with the requested action.
    """
    stimuli = symbols_for(cue)
    symbols, votes, cosine, norms, trace = [], [], [], [], []
    for index, stimulus in enumerate(stimuli, 1):
        if cancelled is not None and cancelled():
            raise InterruptedError("stimulus cancelled")
        def emit(frame):
            on_frame(dict(frame, segment=index, segments=len(stimuli)))

        windows, activity = brain.observe(stimulus, on_frame=emit if on_frame else None,
                                          cancelled=cancelled)
        symbol, reading = decoder.classify(windows)
        pair = reading["window_votes"]
        residual = None
        if pair != [symbol, symbol] or symbol not in _ALPHABET.values():
            symbol = None
        elif symbol == "idle":
            residual = _quiet_norms(windows, decoder.templates)
            if residual is None or max(residual) >= IDLE_NORM_LIMIT:
                symbol = None
        symbols.append(symbol)
        votes.append(pair)
        cosine.append(reading.get("cosine"))
        norms.append(residual)
        trace.extend(dict(row, segment=index) for row in activity)
    decoded = _READ.get(tuple(symbols))
    return decoded, dict(symbols=symbols, window_votes=votes, cosine=cosine,
                         idle_relative_norms=norms), trace

"""Repeatable kiosk-guide evals; synthetic observations, real routes, never a robot transport."""
import argparse
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import time
from types import SimpleNamespace
from uuid import uuid4

from malecns_backend.api.routes.guide import chat
from malecns_lab.exhibit.agent import VisitorAgent
from malecns_lab.exhibit.agent_activity import _atlas
from malecns_lab.exhibit.agent_config import KEYS
from malecns_lab.exhibit.agent_provider import ProviderError
from malecns_lab.exhibit.contract import MENU

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "tests/fixtures/pip-eval.json"


def frame(left, right, at):
    return dict(graph_sha256=_atlas()[0], end_ms=at, span_ms=5, spikes=left+right,
                group_spikes=dict(R16_L=left, R16_R=right, L1L2_L=0, L1L2_R=0),
                group_current=dict(L1L2_L=0, L1L2_R=0), sample_time_ms_body_id=[])


@dataclass
class Exhibit:
    """The same guide route as the screens; this adapter can only collect receipts."""
    mode = "real"
    effects: list = field(default_factory=list)

    def snapshot(self):
        return dict(instance="eval", session="demo", seq=1, catalog=MENU, graph={"sha256": _atlas()[0]},
                    current=dict(id="A", cue="right", phase="sent", frames=[frame(11, 3, 5), frame(91, 99, 10)]))

    def claim_agent_turn(self, turn, seq):
        if seq != 1 or len(turn) != 32:
            raise ValueError("invalid test turn")

    def execute_agent(self, cue, seq, *, spoken=None):
        self.effects.append(["request", cue])
        return {"status":"requested"}


class CountedAgent(VisitorAgent):
    calls = 0

    def _completion(self, *args, **kwargs):
        self.calls += 1
        return super()._completion(*args, **kwargs)


def evaluate(agent, case, iteration):
    exhibit = Exhibit()
    server = SimpleNamespace(app=exhibit, agent=agent)
    previous, history, rows = {}, [], []
    for turn in case["turns"]:
        question = turn["q"]
        body = dict(turn=uuid4().hex, text=question, focus=previous.get("focus"), topic=previous.get("topic"),
                    history=history[-2:], **turn.get("body", {}))
        started, first, parts = time.perf_counter(), None, []
        before = agent.calls
        exhibit.effects.clear()

        def emit(kind, **fields):
            nonlocal first
            if kind == "delta":
                if first is None:
                    first = time.perf_counter()
                parts.append(fields["text"])

        errors = []
        try:
            _, reply = chat(server, body, emit=emit)
        except ProviderError as exc:
            errors.append(str(exc))
            reply = {}
        text = reply.get("text", "")
        lang = turn.get("lang", "zh")
        if lang != reply.get("lang") or not re.search(r"[A-Za-z]" if lang=="en" else r"[\u3400-\u9fff]",text):
            errors.append("language")
        if lang == "en" and re.search(r"[\u3400-\u9fff]", text):
            errors.append("mixed language")
        for pat in turn["check"]:
            if not re.search(pat, text, re.I):
                errors.append("missing: " + pat)
        for pat in turn.get("exclude", []):
            if re.search(pat, text, re.I):
                errors.append("unexpected: " + pat)
        effects = exhibit.effects.copy()
        if reply.get("open"): effects.append(["open", reply["open"]])
        if reply.get("cell"): effects.append(["cell", reply["cell"].get("id")])
        if effects != ([turn["effect"]] if "effect" in turn else []):
            errors.append("wrong or unexpected effect")
        if (parts and "".join(parts) != text) or (turn.get("stream") and (not parts or agent.calls-before != 1)):
            errors.append("stream / single call")
        if reply.get("error"): errors.append(reply["error"])
        rows.append(dict(round=iteration, case=case["id"], question=question, reply=text, effects=effects, errors=errors,
                         calls=agent.calls-before, chunks=len(parts), first_text_ms=round((first-started)*1000) if first else None,
                         elapsed_ms=round((time.perf_counter()-started)*1000)))
        previous = reply
        if reply.get("question"):
            history.append({"role": "user", "content": reply["question"]})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="use the exhibit's configured cloud model; billed by the provider")
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--case", action="append", default=[], dest="ids", help="repeatable case ID")
    parser.add_argument("--out", type=Path, help="save rubric failures, full public responses and first-text timings as JSON")
    args = parser.parse_args()
    cases = json.loads(CASES.read_text())
    if args.rounds < 1 or set(args.ids)-{c["id"] for c in cases}:
        parser.error("use positive rounds and existing case IDs")
    cases = [c for c in cases if (args.live or not c.get("live_only")) and (not args.ids or c["id"] in args.ids)]
    if not cases: parser.error("no matching cases for this mode")
    if not args.live:
        for key in KEYS:
            os.environ.pop(key, None)
    agent = CountedAgent(ROOT / ".env" if args.live else None)
    if args.live and not agent.cloud:
        parser.error("no configured streaming provider; no live evaluation ran")
    rows = []
    # Version the writer and its topic-scoped context, not just the base prompt.
    exhibit = ROOT / "src/malecns_lab/exhibit"
    digest = hashlib.sha256(agent.guide.encode())
    for name in ("prompts/pip.persona.txt", "agent_style.py", "pip_facts.py"):
        digest.update((exhibit / name).read_bytes())
    digest = digest.hexdigest()[:12]
    print(f"mode={'live' if args.live else 'offline'} model={agent.model or 'local'} prompt={digest}", flush=True)
    for n in range(1, args.rounds + 1):
        batch = [r for case in cases for r in evaluate(agent, case, n)]
        rows.extend(batch)
        print(f"round {n}: {sum(not r['errors'] for r in batch)}/{len(batch)} turns", flush=True)
        for r in batch:
            if r["errors"]: print(r["case"] + ": " + "; ".join(r["errors"]), flush=True)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(dict(mode="live" if args.live else "offline", model=agent.model, prompt=digest,
                                            rows=rows), ensure_ascii=False, indent=2)+"\n")
    print(f"{sum(not r['errors'] for r in rows)}/{len(rows)} turns passed; {agent.calls} provider calls")
    return int(any(r["errors"] for r in rows))


if __name__ == "__main__":
    raise SystemExit(main())
